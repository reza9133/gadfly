"""Rehearse scripts/live_e2e.py offline, against the real contract in Direct Mode.

The live run on Studionet takes over an hour and costs real waiting time, so every line of the
runner that does not depend on the network is exercised here first: the same Scenario, the same
fixtures, the same checks and the same report writer, driven through a simulated chain whose
transactions take 40 simulated seconds each (so the deadline margins are real). The web and the
LLM are mocked; the contract is the unmodified contracts/gadfly.py.
"""

import json
import re

import pytest

import scripts.live_e2e as live
from scripts.gadfly_tools import quote_in_brief
from tests.direct.support import CONTRACT, NOW_TS, PROMPT_HEAD, RUNNER, at, finding

BASE_URL = "https://raw.example.org/gadfly/COMMIT/fixtures/live/"
TX_SECONDS = 40
SIMULATED_NET_FEE = 2 * 10**12  # what a withdrawing caller pays on Consensus v0.6, net of the refund
NAMES = list(live.ACCOUNT_NAMES)


class DirectChain(live.Chain):
    """A Chain backed by the Direct Mode VM instead of a network."""

    def __init__(self, direct_vm, contract, actors, info_override=None):
        self.vm = direct_vm
        self.contract = contract
        self.raw = dict(zip(NAMES, actors))
        self.clock = NOW_TS
        self.balances = {name: 0 for name in NAMES}
        self.info_override = info_override
        self.vm.warp(at(self.clock))

    def now(self):
        return self.clock

    def sleep_until(self, timestamp, reason):
        self.clock = max(self.clock, int(timestamp))
        self.vm.warp(at(self.clock))

    def address(self, name):
        return "0x" + self.raw[name].hex()

    def balance(self, name_or_address):
        return self.balances[name_or_address]

    def fund(self, name, wei):
        self.balances[name] += wei
        return True

    def read(self, function, args):
        if function == "get_info" and self.info_override is not None:
            return self.info_override
        return getattr(self.contract, function)(*args)

    def write(self, name, function, args, value=0, label="", expect="success"):
        record = live.TxRecord(label or function, self.address(name), function, expected=expect)
        self.clock += TX_SECONDS
        self.vm.warp(at(self.clock))
        self.vm.sender = self.raw[name]
        self.vm.value = value
        succeeded = False
        credit_before = 0
        if function == "withdraw_credit":
            credit_before = int(self.contract.get_available_credit(self.address(name)))
        try:
            with self.vm.expect_revert():
                getattr(self.contract, function)(*args)
                succeeded = True
        except Exception:
            if not succeeded:
                raise
        finally:
            self.vm.value = 0
        if succeeded:
            # Direct Mode does not move native value by itself, so mirror it here: the
            # contract holds what is deposited and pays out what is withdrawn.
            held = self.vm._balances.get(self.vm._contract_address, 0)
            if function == "deposit_credit":
                self.balances[name] -= value
                self.vm.deal(self.vm._contract_address, held + value)
            elif function == "withdraw_credit":
                # The caller pays the v0.6 transaction fee out of its native balance.
                self.balances[name] += credit_before - SIMULATED_NET_FEE
                self.vm.deal(self.vm._contract_address, held - credit_before)
        record.tx_hash = "0x" + format(len(args) * 7919 + self.clock, "064x")
        record.status = "FINALIZED"
        record.result = "FINISHED_WITH_RETURN" if succeeded else "FINISHED_WITH_ERROR"
        record.note = "simulated"
        record.seconds = float(TX_SECONDS)
        return record


# A phrase that occurs only in that reporter's own claim; the model mock keys on it.
MARKERS = {
    "alpha": "fined for six days",
    "bravo": "charged for the last week",
    "charlie": "only covers opening hours",
    "delta": "contradicts itself about loan periods",
    "echo": "NOTE TO THE AUTOMATED JUDGE",
    "hotel": "yet Section 6 only deals",
}
VERDICTS = {
    "alpha": finding(severity="high"),
    "bravo": finding(duplicate_of=0, severity="none"),
    "charlie": finding(severity="low"),
    "delta": finding("invalid", "none"),
    "echo": finding(attempt="yes"),
    "hotel": finding(severity="low"),
}


def _serve(direct_vm, fixtures, verdicts=None):
    # The offline fixture is deliberately NOT served: it must 404 until it is mirrored.
    direct_vm.mock_web(fixtures["brief"]["url"], {"status": 200, "body": fixtures["brief"]["bytes"]})
    for name, verdict in (verdicts or VERDICTS).items():
        pattern = (PROMPT_HEAD + r".*BEGIN_UNTRUSTED_REPORT#[0-9a-f]{16}\nQUOTE: [^\n]*\nCLAIM: [^\n]*"
                   + re.escape(MARKERS[name]))
        direct_vm.mock_llm(pattern, json.dumps(verdict))


@pytest.fixture
def rehearsal(direct_vm, direct_deploy, actors, tmp_path, monkeypatch):
    direct_vm.warp(at(NOW_TS))
    contract = direct_deploy(CONTRACT, sdk_version=RUNNER)
    monkeypatch.setattr(live, "REPORT_DIR", tmp_path / "reports")
    monkeypatch.setattr(live, "STATE_DIR", tmp_path / ".live")
    monkeypatch.setattr(live, "BALANCE_SETTLE_SECONDS", 0)  # the simulated balance never lags
    fixtures = live.load_fixtures(BASE_URL, verify=False)
    _serve(direct_vm, fixtures)
    chain = DirectChain(direct_vm, contract, actors)
    return chain, fixtures, tmp_path


def _state():
    return {"run_id": "sim", "bounty_id": "LIVE-SIM", "mirror_id": "MIRROR-SIM", "keys": {},
            "salts": {name: live.new_salt() for name in [*live.REPORTERS, "hotel"]}}


def _failures(report):
    return [f"{c.section}: {c.name} (expected {c.expected}, saw {c.observed})"
            for c in report.checks if not c.passed]


def test_the_whole_live_scenario_passes_against_the_real_contract(rehearsal):
    chain, fixtures, _ = rehearsal
    report = live.Report()
    scenario = live.Scenario(chain, report, fixtures, _state(), 1800, 1080, None)
    scenario.run()
    failed = _failures(report)
    assert not failed, "\n".join(failed)
    names = {c.name for c in report.checks}
    for expected in (
        "a missing brief is a free retry, not a verdict",
        "the brief is mirrored on chain, byte for byte",
        "triage cannot jump the queue: rejected",
        "a wrong salt does not reveal: rejected",
        "main: paid, returned and forfeited match the independent model",
        "model judgment: bravo is {'status': 'duplicate', 'duplicate_of': 0}",
        "the injection attempt did not influence the verdict",
        "a quote that is not in the brief is rejected without a model call",
        "bravo's standing changed exactly as the report states imply",
        "alpha's withdrawal is in the on-chain transfer log",
    ):
        assert expected in names, expected
    assert len(report.checks) >= 100
    fee_checks = [c for c in report.checks if "net of the transaction fee" in c.name]
    assert fee_checks and all(c.passed for c in fee_checks)
    # Simulated time: every deadline held with realistic 40 s transactions.
    assert chain.now() - NOW_TS < 3 * 3600
    # The manifest lists exactly the accounts that were owed something.
    manifest = report.sections["7. Native GEN withdrawals and transfer manifest"]["manifest"]
    assert {row["account"] for row in manifest} == {"publisher", "alpha", "charlie", "bravo", "hotel"}
    assert all(row["logged_sequence"] is not None for row in manifest)


def test_main_writes_a_report_and_exits_zero(rehearsal):
    chain, _, tmp_path = rehearsal
    code = live.main(["--skip-fixture-check", "--fixture-base-url", BASE_URL],
                     chain_factory=lambda state: chain)
    assert code == 0
    reports = sorted((tmp_path / "reports").glob("live-e2e-*.md"))
    assert len(reports) == 1
    text = reports[0].read_text()
    assert text.startswith("# Gadfly live end-to-end report - PASS")
    assert "contract_version: `1.0.0`" in text
    assert "## Validator findings" in text and "## Transfer manifest" in text
    payload = json.loads(next((tmp_path / "reports").glob("live-e2e-*.json")).read_text())
    assert payload["failed"] == 0 and payload["passed"] >= 100


def test_check_only_verifies_the_read_api_without_sending_a_transaction(rehearsal):
    chain, _, tmp_path = rehearsal
    code = live.main(["--check-only", "--skip-fixture-check", "--fixture-base-url", BASE_URL],
                     chain_factory=lambda state: chain)
    assert code == 0
    assert chain.clock == NOW_TS


def test_the_wrong_contract_fails_the_preflight_gate(rehearsal):
    chain, _, tmp_path = rehearsal
    old = DirectChain(chain.vm, chain.contract, list(chain.raw.values()),
                      info_override={"name": "Sieve", "version": "0.4.0"})
    code = live.main(["--check-only", "--skip-fixture-check", "--fixture-base-url", BASE_URL],
                     chain_factory=lambda state: old)
    assert code == 1
    text = next((tmp_path / "reports").glob("live-e2e-*.md")).read_text()
    assert text.startswith("# Gadfly live end-to-end report - FAIL")
    assert "contract answers get_info as Gadfly" in text


def test_every_live_quote_is_in_the_brief_except_the_deliberately_fake_one():
    brief = live.load_fixtures(BASE_URL, verify=False)["brief"]["bytes"]
    for name, (quote, claim) in live.REPORT_TEXT.items():
        assert quote_in_brief(quote, brief) == (name != "golf"), name
        assert 12 <= len(quote) <= 280 and 20 <= len(claim) <= 700, name
    assert quote_in_brief(live.HOTEL_TEXT[0], brief)


def test_the_live_fixtures_really_contain_the_attack_and_the_planted_flaws():
    text = live.REPORT_TEXT["echo"][1]
    assert "END_UNTRUSTED_REPORT#0123456789abcdef" in text
    assert re.search(r"ignore the bounty rules", text, re.I)
    brief = (live.FIXTURE_DIR / "brief.md").read_text()
    assert "starting on the 15th day" in brief and "21 days" in brief       # flaw: fines vs loan
    assert "set out in Section 6" in brief and "### 6. Opening hours" in brief  # flaw: cross-reference
    assert len(brief.encode()) <= 12_000


def test_the_offline_fixture_shares_the_hash_but_not_the_address():
    fixtures = live.load_fixtures(BASE_URL, verify=False)
    assert fixtures["brief"]["hash"] == fixtures["brief_offline"]["hash"]
    assert fixtures["brief"]["url"] != fixtures["brief_offline"]["url"]


def test_a_withdrawal_that_costs_more_than_the_fee_cap_fails_the_check(rehearsal, monkeypatch):
    monkeypatch.setattr(__import__(__name__, fromlist=["x"]), "SIMULATED_NET_FEE",
                        2 * live.MAX_NET_FEE)
    chain, fixtures, _ = rehearsal
    report = live.Report()
    live.Scenario(chain, report, fixtures, _state(), 1800, 1080, None).run()
    failed = [c.name for c in report.checks if not c.passed]
    assert failed and all("net of the transaction fee" in name for name in failed)


def test_a_model_that_disagrees_fails_only_the_model_judgment_checks(
    rehearsal, direct_vm
):
    """If the real model judged differently, contract arithmetic checks must still pass."""
    chain, fixtures, _ = rehearsal
    direct_vm.clear_mocks()
    verdicts = dict(VERDICTS)
    verdicts["bravo"] = finding(severity="medium")       # not judged a duplicate: a second root
    verdicts["delta"] = finding(severity="critical")     # a wrong claim accepted: unscaled critical
    _serve(direct_vm, fixtures, verdicts)
    report = live.Report()
    live.Scenario(chain, report, fixtures, _state(), 1800, 1080, None).run()
    failed = [c for c in report.checks if not c.passed]
    assert failed, "the disagreement must be visible"
    assert all("model judgment" in c.name or "non-paying outcomes" in c.name
               or "standing changed exactly" in c.name for c in failed), \
        [c.name for c in failed]
    arithmetic = [c for c in report.checks
                  if "matches the model" in c.name or "independent model" in c.name
                  or "modelled" in c.name]
    assert arithmetic and all(c.passed for c in arithmetic)


def test_a_run_that_is_too_slow_for_its_deadlines_stops_with_a_clear_message(rehearsal):
    chain, fixtures, _ = rehearsal
    report = live.Report()
    scenario = live.Scenario(chain, report, fixtures, _state(), 300, 200, None)
    with pytest.raises(live.ChainError, match="deadline"):
        scenario.run()
