"""Everything that crosses the contract boundary must be encodable as GenVM calldata.

Direct Mode round-trips call *arguments* through calldata but not return values or the result a
leader hands to its validators, so a tuple, a set or a non-string dict key would pass every other
test and then fail on a real network. These tests encode every view result and every leader result.
"""

import pytest

from tests.direct.support import (
    BOUNTY_ID, BRIEF, BRIEF_URL, PROMPT_HEAD, Q_DVD, Q_LOAN, Q_XREF, REVEAL_BY, Spec, addr, at,
    deploy, finalize, report_of, run_to_triage, triage,
)


@pytest.fixture
def encoded(monkeypatch, direct_vm, direct_deploy):
    contract = deploy(direct_vm, direct_deploy)
    import genlayer as gl
    from genlayer import calldata

    seen = {"leaders": 0}
    original = gl.vm.run_nondet

    def checked(leader_fn, validator_fn):
        def leader():
            out = leader_fn()
            calldata.encode(out)  # raises on anything calldata cannot represent
            seen["leaders"] += 1
            return out

        return original(leader, validator_fn)

    monkeypatch.setattr(gl.vm, "run_nondet", checked)
    return contract, calldata, seen


def test_every_leader_result_and_view_result_is_calldata_encodable(
    direct_vm, actors, encoded
):
    contract, calldata, seen = encoded
    publisher = actors[0]
    specs = [
        Spec("alpha", actors[1], "valid_high"),
        Spec("bravo", actors[2], "dup0", quote=Q_LOAN),
        Spec("charlie", actors[3], "invalid", quote=Q_XREF),
        Spec("delta", actors[4], "injection", quote=Q_DVD),
        Spec("golf", actors[7], "valid_low", quote="This sentence is nowhere in the brief."),
        Spec("echo", actors[5], "unclear"),
    ]
    run_to_triage(contract, direct_vm, publisher, specs)
    for index in range(6):
        triage(contract, direct_vm, publisher, index)  # valid, duplicate, invalid, injection, evidence, inconclusive
    # The last report stays in the queue: provoke the two failure shapes on it.
    retry = report_of(contract, publisher, 5)["retry_at"]
    direct_vm.warp(at(retry))
    direct_vm.clear_mocks()
    direct_vm.mock_web(BRIEF_URL, {"status": 200, "body": BRIEF})
    direct_vm.mock_llm(PROMPT_HEAD, "garbage")          # a model failure result
    triage(contract, direct_vm, publisher, 5)
    direct_vm.warp(at(report_of(contract, publisher, 5)["retry_at"]))
    direct_vm.mock_web(BRIEF_URL, {"status": 503, "body": b""})  # a brief-fault failure result
    triage(contract, direct_vm, publisher, 5)
    assert seen["leaders"] == 8

    calldata.encode(contract.get_info())
    calldata.encode(contract.get_accounting())
    calldata.encode(contract.get_bounty(addr(publisher), BOUNTY_ID))
    calldata.encode(contract.get_bounty_bundle(addr(publisher), BOUNTY_ID))
    calldata.encode(contract.get_payout_plan(addr(publisher), BOUNTY_ID))
    calldata.encode(contract.get_triage_queue(addr(publisher), BOUNTY_ID))
    calldata.encode(contract.list_bounties(0, 5))
    calldata.encode(contract.get_standing(addr(publisher)))
    calldata.encode(contract.get_brief_mirror(addr(publisher), BOUNTY_ID))
    calldata.encode(contract.get_available_credit(addr(publisher)))
    for index in range(6):
        calldata.encode(report_of(contract, publisher, index))
    direct_vm.warp(at(REVEAL_BY + 4 * 24 * 3600))
    finalize(contract, direct_vm, actors[9], publisher)
    calldata.encode(contract.get_bounty_bundle(addr(publisher), BOUNTY_ID))
    direct_vm.sender = actors[1]
    contract.withdraw_credit()
    calldata.encode(contract.list_transfers(0, 5))
    calldata.encode(contract.get_transfer_count())


def test_the_calldata_round_trip_preserves_negative_pointers(direct_vm, actors, encoded):
    contract, calldata, _ = encoded
    publisher = actors[0]
    run_to_triage(contract, direct_vm, publisher, [Spec("alpha", actors[1], "valid_high")])
    queue = contract.get_triage_queue(addr(publisher), BOUNTY_ID)
    assert calldata.decode(calldata.encode(queue)) == queue
    triage(contract, direct_vm, publisher, 0)
    empty = contract.get_triage_queue(addr(publisher), BOUNTY_ID)
    assert empty["next_index"] == -1
    assert calldata.decode(calldata.encode(empty)) == empty
    report = report_of(contract, publisher, 0)
    assert report["duplicate_of"] == -1
    assert calldata.decode(calldata.encode(report)) == report
