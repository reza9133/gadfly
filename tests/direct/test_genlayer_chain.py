"""GenLayerChain against a fake genlayer-py client: Consensus v0.6 fees and funding rules.

Studio v0.123 rejects deploys and writes that carry no ``fees``. Nothing here touches a
network: the client is a recorder, so the wrapper logic in scripts/live_e2e.py (fee estimation,
fallback, failed-deploy detection, fee buffers) is pinned without a live run.
"""

import pytest

import scripts.live_e2e as live

CONTRACT_ADDRESS = "0x" + "ab" * 20
DEPLOYED_ADDRESS = "0x" + "cd" * 20
WRITE_FEES = {"distribution": {"marker": "write"}, "feeValue": 111}
GENERIC_FEES = {"distribution": {"marker": "generic"}, "feeValue": 222}


class _Account:
    address = "0x" + "11" * 20


def _receipt(result="SUCCESS", **extra):
    receipt = {
        "status_name": "FINALIZED",
        "consensus_data": {"leader_receipt": [{"execution_result": result}]},
    }
    receipt.update(extra)
    return receipt


class FakeClient:
    def __init__(self, write_estimate_error=None, receipt=None):
        self.write_estimate_error = write_estimate_error
        self.receipt = receipt if receipt is not None else _receipt()
        self.calls = []

    def estimate_transaction_fees_for_write(self, **kwargs):
        self.calls.append(("estimate_for_write", kwargs))
        if self.write_estimate_error:
            raise self.write_estimate_error
        return WRITE_FEES

    def estimate_transaction_fees(self, *args, **kwargs):
        self.calls.append(("estimate", kwargs))
        return GENERIC_FEES

    def write_contract(self, **kwargs):
        self.calls.append(("write_contract", kwargs))
        return "0xwrite"

    def deploy_contract(self, **kwargs):
        self.calls.append(("deploy_contract", kwargs))
        return "0xdeploy"

    def wait_for_transaction_receipt(self, **kwargs):
        self.calls.append(("wait", kwargs))
        return self.receipt

    def names(self):
        return [name for name, _ in self.calls]

    def kwargs_of(self, name):
        return next(kwargs for call, kwargs in self.calls if call == name)


@pytest.fixture
def make_chain(monkeypatch, tmp_path):
    monkeypatch.setattr(live, "MIN_RPC_GAP_SECONDS", 0)
    monkeypatch.setattr(live, "STATE_DIR", tmp_path / ".live")

    def build(client):
        chain = live.GenLayerChain.__new__(live.GenLayerChain)
        chain.contract = CONTRACT_ADDRESS
        chain.state = {"keys": {}}
        chain.rpc_url = live.DEFAULT_RPC
        chain.wait_seconds = 60
        chain._last_rpc = 0.0
        chain.accounts = {name: _Account() for name in list(live.ACCOUNT_NAMES)}
        chain.client = client
        return chain

    return build


def test_write_attaches_the_simulated_v06_fees(make_chain):
    client = FakeClient()
    chain = make_chain(client)
    record = chain.write("alpha", "commit_report", ["0xpub", "B-1", "0xabc"], value=7, label="alpha commits")
    assert record.tx_hash == "0xwrite"
    assert record.result == "FINISHED_WITH_RETURN"
    estimate = client.kwargs_of("estimate_for_write")
    assert estimate == {"address": CONTRACT_ADDRESS, "function_name": "commit_report",
                        "account": chain.accounts["alpha"], "args": ["0xpub", "B-1", "0xabc"], "value": 7}
    sent = client.kwargs_of("write_contract")
    assert sent["fees"] is WRITE_FEES
    assert sent["value"] == 7 and sent["function_name"] == "commit_report"
    assert "estimate" not in client.names()
    assert client.names().index("estimate_for_write") < client.names().index("write_contract")


def test_write_falls_back_to_the_generic_estimate_when_the_simulation_fails(make_chain):
    client = FakeClient(write_estimate_error=RuntimeError("simulation reverted"))
    chain = make_chain(client)
    record = chain.write("stranger", "withdraw_credit", [], label="stranger withdraws",
                         expect="revert")
    assert client.names()[:3] == ["estimate_for_write", "estimate", "write_contract"]
    assert client.kwargs_of("write_contract")["fees"] is GENERIC_FEES
    assert record.tx_hash == "0xwrite"


def test_an_expected_revert_is_reported_from_the_leader_receipt(make_chain):
    client = FakeClient(receipt=_receipt("ERROR"))
    chain = make_chain(client)
    record = chain.write("stranger", "withdraw_credit", [], expect="revert")
    assert record.result == "FINISHED_WITH_ERROR"
    assert record.succeeded is False


def test_deploy_attaches_v06_fees_and_returns_the_new_address(make_chain):
    client = FakeClient(receipt=_receipt(contract_address=DEPLOYED_ADDRESS))
    chain = make_chain(client)
    assert chain.deploy("# v0.4.0\nclass Gadfly: ...") == DEPLOYED_ADDRESS
    sent = client.kwargs_of("deploy_contract")
    assert sent["fees"] is GENERIC_FEES
    assert sent["account"] is chain.accounts["publisher"] and sent["args"] == []
    assert client.names().index("estimate") < client.names().index("deploy_contract")


def test_a_deployment_that_finished_with_an_error_is_fatal(make_chain):
    client = FakeClient(receipt=_receipt("ERROR", contract_address=DEPLOYED_ADDRESS))
    chain = make_chain(client)
    with pytest.raises(live.ChainError, match="finished with an error"):
        chain.deploy("# v0.4.0\nclass Gadfly: ...")


def test_a_rate_limited_write_is_retried(make_chain, monkeypatch):
    monkeypatch.setattr(live.time, "sleep", lambda seconds: None)
    client = FakeClient()
    attempts = []
    original = client.write_contract

    def flaky(**kwargs):
        attempts.append(1)
        if len(attempts) < 3:
            raise RuntimeError("HTTP 429 Too Many Requests")
        return original(**kwargs)

    client.write_contract = flaky
    chain = make_chain(client)
    record = chain.write("alpha", "commit_report", [])
    assert len(attempts) == 3 and record.tx_hash == "0xwrite"


def test_rpc_pacing_stays_under_the_studionet_rate_limit():
    assert live.MIN_RPC_GAP_SECONDS >= 1.5


class _StubChain:
    def address(self, name):
        return "0x" + name.encode().hex().ljust(40, "0")[:40]


def test_every_account_gets_a_one_gen_fee_buffer_including_stranger_and_hotel():
    scenario = live.Scenario(_StubChain(), live.Report(), {},
                             {"bounty_id": "B", "mirror_id": "M", "salts": {}}, 1800, 1080, None)
    needs = scenario.funding_needs()
    assert set(needs) == set(live.ACCOUNT_NAMES)
    assert {"publisher", "hotel", "stranger", *live.REPORTERS} == set(needs)
    assert all(wei >= 10**18 for wei in needs.values())
    assert needs["publisher"] == 2 * live.POOL + 10**18  # two pools: main and mirror bounty
    assert needs["alpha"] == live.BOND + 10**18
    assert needs["hotel"] == live.BOND + 10**18
    assert needs["stranger"] == 10**18


def test_the_pool_is_the_smallest_the_contract_accepts_for_the_unit():
    assert live.POOL == 15 * live.UNIT and live.BOND <= live.POOL
    assert live.WEIGHTS == {"low": 1, "medium": 3, "high": 7, "critical": 15}
