"""Sealing, withdrawing and revealing reports."""

import pytest

from scripts.gadfly_tools import commitment as client_commitment
from tests.direct.support import (
    BOND, BOUNTY_ID, NOW_TS, Q_DVD, Q_FINES, Q_LOAN, REVEAL_BY, SEAL_BY, Spec, addr, at,
    bounty_of, check_books, commit, credit, deploy, deposit, open_bounty, report_of, reveal,
)


def _setup(direct_vm, direct_deploy, actors, **kwargs):
    contract = deploy(direct_vm, direct_deploy)
    open_bounty(contract, direct_vm, actors[0], **kwargs)
    direct_vm.warp(at(NOW_TS + 30))
    return contract


def test_commit_locks_the_bond_and_returns_sequential_slots(direct_vm, direct_deploy, actors):
    publisher = actors[0]
    contract = _setup(direct_vm, direct_deploy, actors)
    slots = [commit(contract, direct_vm, publisher, Spec(f"r{i}", actors[1 + i])) for i in range(3)]
    assert slots == [0, 1, 2]
    assert bounty_of(contract, publisher)["report_count"] == 3
    accounting = contract.get_accounting()
    assert accounting["total_locked_bonds"] == 3 * BOND
    for position in range(3):
        report = report_of(contract, publisher, position)
        assert report["status"] == "committed" and report["bond_wei"] == BOND
        assert report["quote"] == "" and report["claim"] == ""
        assert report["reporter"].lower() == addr(actors[1 + position])
        assert credit(contract, actors[1 + position]) == 0
    check_books(contract, actors[:5], [(publisher, BOUNTY_ID)])
    assert contract.get_standing(addr(publisher))["reports_received"] == 3
    assert contract.get_standing(addr(actors[1]))["reports_committed"] == 1


def test_commit_window_closes_exactly_at_the_sealing_deadline(direct_vm, direct_deploy, actors):
    publisher, reporter = actors[0], actors[1]
    contract = _setup(direct_vm, direct_deploy, actors, max_reports=2)
    spec = Spec("alpha", reporter)
    direct_vm.warp(at(SEAL_BY - 1))
    commit(contract, direct_vm, publisher, spec)
    direct_vm.warp(at(SEAL_BY))
    deposit(contract, direct_vm, reporter, BOND)
    direct_vm.sender = reporter
    with direct_vm.expect_revert("Sealing is closed"):
        contract.commit_report(addr(publisher), BOUNTY_ID, Spec("b", reporter, ordinal=1).seal(publisher))
    assert bounty_of(contract, publisher)["report_count"] == 1


def test_commit_gates_publisher_commitment_credit_capacity_and_unknown_bounty(
    direct_vm, direct_deploy, actors
):
    publisher, reporter = actors[0], actors[1]
    contract = _setup(direct_vm, direct_deploy, actors, max_reports=2)
    # Publisher cannot report on their own bounty.
    deposit(contract, direct_vm, publisher, BOND)
    direct_vm.sender = publisher
    with direct_vm.expect_revert("Publisher cannot report"):
        contract.commit_report(addr(publisher), BOUNTY_ID, Spec("p", publisher).seal(publisher))
    # Bad commitment text.
    deposit(contract, direct_vm, reporter, BOND)
    direct_vm.sender = reporter
    with direct_vm.expect_revert("Invalid SHA-256"):
        contract.commit_report(addr(publisher), BOUNTY_ID, "0x1234")
    # Not enough credit.
    direct_vm.sender = actors[5]
    with direct_vm.expect_revert("Insufficient available credit"):
        contract.commit_report(addr(publisher), BOUNTY_ID, Spec("c", actors[5]).seal(publisher))
    assert bounty_of(contract, publisher)["report_count"] == 0
    # Capacity.
    commit(contract, direct_vm, publisher, Spec("d", actors[2]))
    commit(contract, direct_vm, publisher, Spec("e", actors[3]))
    deposit(contract, direct_vm, actors[4], BOND)
    direct_vm.sender = actors[4]
    with direct_vm.expect_revert("Bounty is full"):
        contract.commit_report(addr(publisher), BOUNTY_ID, Spec("f", actors[4]).seal(publisher))
    with direct_vm.expect_revert("Bounty not found"):
        contract.commit_report(addr(publisher), "nope", Spec("f", actors[4]).seal(publisher))
    check_books(contract, actors[:6], [(publisher, BOUNTY_ID)])


def test_a_reporter_may_seal_at_most_three_reports_per_bounty(direct_vm, direct_deploy, actors):
    publisher, reporter = actors[0], actors[1]
    contract = _setup(direct_vm, direct_deploy, actors)
    for ordinal in range(3):
        slot = commit(contract, direct_vm, publisher, Spec(f"r{ordinal}", reporter, ordinal=ordinal))
        assert slot == ordinal
        assert report_of(contract, publisher, ordinal)["ordinal"] == ordinal
    deposit(contract, direct_vm, reporter, BOND)
    direct_vm.sender = reporter
    with direct_vm.expect_revert("Reporter limit reached"):
        contract.commit_report(addr(publisher), BOUNTY_ID, Spec("r3", reporter, ordinal=3).seal(publisher))
    # Another bounty has its own counter.
    open_bounty(contract, direct_vm, publisher, "B-002")
    commit(contract, direct_vm, publisher, Spec("x", reporter), "B-002", topup=False)


def test_withdrawing_refunds_the_bond_but_keeps_the_slot_used(direct_vm, direct_deploy, actors):
    publisher, reporter, other = actors[0], actors[1], actors[2]
    contract = _setup(direct_vm, direct_deploy, actors, max_reports=2)
    spec = Spec("alpha", reporter)
    commit(contract, direct_vm, publisher, spec)
    commit(contract, direct_vm, publisher, Spec("bravo", other))
    direct_vm.sender = other
    with direct_vm.expect_revert("No sealed report to withdraw"):
        contract.withdraw_report(addr(publisher), BOUNTY_ID, 0)
    direct_vm.sender = reporter
    contract.withdraw_report(addr(publisher), BOUNTY_ID, 0)
    report = report_of(contract, publisher, 0)
    assert report["status"] == "withdrawn" and report["outcome"] == "withdrawn_bond_refunded"
    assert credit(contract, reporter) == BOND
    assert contract.get_accounting()["total_locked_bonds"] == BOND
    check_books(contract, actors[:4], [(publisher, BOUNTY_ID)])
    with direct_vm.expect_revert("No sealed report to withdraw"):
        contract.withdraw_report(addr(publisher), BOUNTY_ID, 0)
    # The slot stays consumed: capacity is still two.
    deposit(contract, direct_vm, actors[3], BOND)
    direct_vm.sender = actors[3]
    with direct_vm.expect_revert("Bounty is full"):
        contract.commit_report(addr(publisher), BOUNTY_ID, Spec("z", actors[3]).seal(publisher))
    # A withdrawn report cannot be revealed.
    direct_vm.warp(at(SEAL_BY))
    direct_vm.sender = reporter
    with direct_vm.expect_revert("No sealed report to reveal"):
        reveal(contract, direct_vm, publisher, spec, 0)
    assert contract.get_standing(addr(reporter))["reports_withdrawn"] == 1


def test_withdrawing_after_the_sealing_deadline_is_refused(direct_vm, direct_deploy, actors):
    publisher, reporter = actors[0], actors[1]
    contract = _setup(direct_vm, direct_deploy, actors)
    commit(contract, direct_vm, publisher, Spec("alpha", reporter))
    direct_vm.warp(at(SEAL_BY))
    direct_vm.sender = reporter
    with direct_vm.expect_revert("Sealing is closed"):
        contract.withdraw_report(addr(publisher), BOUNTY_ID, 0)
    assert report_of(contract, publisher, 0)["status"] == "committed"


def test_reveal_stores_the_normalized_text_when_the_commitment_matches(
    direct_vm, direct_deploy, actors
):
    publisher, reporter = actors[0], actors[1]
    contract = _setup(direct_vm, direct_deploy, actors)
    spec = Spec("alpha", reporter, quote=Q_FINES, claim="MARK-ALPHA   fines start\tearly  and\nnothing resolves it")
    commit(contract, direct_vm, publisher, spec)
    direct_vm.warp(at(SEAL_BY))
    reveal(contract, direct_vm, publisher, spec, 0)
    report = report_of(contract, publisher, 0)
    assert report["status"] == "revealed"
    assert report["quote"] == Q_FINES
    assert report["claim"] == "MARK-ALPHA fines start early and nothing resolves it"
    assert report["revealed_at"] == SEAL_BY
    assert contract.get_standing(addr(reporter))["reports_revealed"] == 1


def test_reveal_commitment_is_insensitive_to_invisible_characters(direct_vm, direct_deploy, actors):
    """The contract and the client tool strip the same invisible characters."""
    publisher, reporter = actors[0], actors[1]
    contract = _setup(direct_vm, direct_deploy, actors)
    spec = Spec("alpha", reporter)
    commit(contract, direct_vm, publisher, spec)
    direct_vm.warp(at(SEAL_BY))
    reveal(contract, direct_vm, publisher, spec, 0,
           quote="An overdue item\u200b accrues a fine of 0.50 per day, starting on the 15th "
                 "day after it was borrowed.\u202e",
           claim=spec.claim.replace(" ", "\u00a0\u2060 ", 1))
    assert report_of(contract, publisher, 0)["quote"] == Q_FINES


def test_reveal_window_boundaries(direct_vm, direct_deploy, actors):
    publisher, reporter = actors[0], actors[1]
    contract = _setup(direct_vm, direct_deploy, actors)
    spec = Spec("alpha", reporter)
    commit(contract, direct_vm, publisher, spec)
    direct_vm.warp(at(SEAL_BY - 1))
    with direct_vm.expect_revert("Reveal window is not open"):
        reveal(contract, direct_vm, publisher, spec, 0)
    direct_vm.warp(at(REVEAL_BY))
    with direct_vm.expect_revert("Reveal window is not open"):
        reveal(contract, direct_vm, publisher, spec, 0)
    direct_vm.warp(at(REVEAL_BY - 1))
    reveal(contract, direct_vm, publisher, spec, 0)
    assert report_of(contract, publisher, 0)["status"] == "revealed"


@pytest.mark.parametrize(
    "tamper",
    [
        {"quote": Q_DVD},
        {"claim": "MARK-ALPHA a different claim that is long enough to pass validation"},
        {"salt": "a" * 40},
    ],
)
def test_reveal_with_wrong_material_reverts_and_changes_nothing(
    direct_vm, direct_deploy, actors, tamper
):
    publisher, reporter = actors[0], actors[1]
    contract = _setup(direct_vm, direct_deploy, actors)
    spec = Spec("alpha", reporter)
    commit(contract, direct_vm, publisher, spec)
    direct_vm.warp(at(SEAL_BY))
    with direct_vm.expect_revert("does not match the sealed commitment"):
        reveal(contract, direct_vm, publisher, spec, 0, **tamper)
    report = report_of(contract, publisher, 0)
    assert report["status"] == "committed" and report["quote"] == ""
    reveal(contract, direct_vm, publisher, spec, 0)  # the honest reveal still works
    assert report_of(contract, publisher, 0)["status"] == "revealed"


def test_only_the_sealing_reporter_can_reveal_and_only_once(direct_vm, direct_deploy, actors):
    publisher, reporter, thief = actors[0], actors[1], actors[2]
    contract = _setup(direct_vm, direct_deploy, actors)
    spec = Spec("alpha", reporter)
    commit(contract, direct_vm, publisher, spec)
    direct_vm.warp(at(SEAL_BY))
    direct_vm.sender = thief
    with direct_vm.expect_revert("No sealed report to reveal"):
        contract.reveal_report(addr(publisher), BOUNTY_ID, 0, spec.quote, spec.claim, spec.salt)
    reveal(contract, direct_vm, publisher, spec, 0)
    with direct_vm.expect_revert("No sealed report to reveal"):
        reveal(contract, direct_vm, publisher, spec, 0)
    with direct_vm.expect_revert("Report not found"):
        reveal(contract, direct_vm, publisher, spec, 5)


@pytest.mark.parametrize(
    "overrides,message",
    [
        ({"quote": "too short"}, "Invalid quote"),
        ({"quote": "q" * 281}, "Invalid quote"),
        ({"claim": "short claim"}, "Invalid claim"),
        ({"claim": "c" * 701}, "Invalid claim"),
        ({"salt": "short"}, "Invalid salt"),
        ({"salt": "has spaces in the salt value!!"}, "Invalid salt"),
    ],
)
def test_reveal_rejects_out_of_range_fields(direct_vm, direct_deploy, actors, overrides, message):
    publisher, reporter = actors[0], actors[1]
    contract = _setup(direct_vm, direct_deploy, actors)
    spec = Spec("alpha", reporter)
    commit(contract, direct_vm, publisher, spec)
    direct_vm.warp(at(SEAL_BY))
    with direct_vm.expect_revert(message):
        reveal(contract, direct_vm, publisher, spec, 0, **overrides)
    assert report_of(contract, publisher, 0)["status"] == "committed"


def test_a_commitment_cannot_be_reused_for_a_second_slot(direct_vm, direct_deploy, actors):
    """The ordinal inside the commitment binds each sealed report to one slot."""
    publisher, reporter = actors[0], actors[1]
    contract = _setup(direct_vm, direct_deploy, actors)
    spec = Spec("alpha", reporter)
    first = commit(contract, direct_vm, publisher, spec)
    second = commit(contract, direct_vm, publisher, spec)  # same hash, now ordinal 1 on chain
    assert (first, second) == (0, 1)
    direct_vm.warp(at(SEAL_BY))
    reveal(contract, direct_vm, publisher, spec, 0)
    with direct_vm.expect_revert("does not match the sealed commitment"):
        reveal(contract, direct_vm, publisher, spec, 1)
    assert report_of(contract, publisher, 1)["status"] == "committed"


def test_three_reports_from_one_reporter_reveal_with_their_own_ordinals(
    direct_vm, direct_deploy, actors
):
    publisher, reporter = actors[0], actors[1]
    contract = _setup(direct_vm, direct_deploy, actors)
    specs = [Spec(f"r{n}", reporter, quote=q, ordinal=n)
             for n, q in enumerate([Q_FINES, Q_LOAN, Q_DVD])]
    for spec in specs:
        commit(contract, direct_vm, publisher, spec)
    direct_vm.warp(at(SEAL_BY))
    for slot, spec in enumerate(specs):
        reveal(contract, direct_vm, publisher, spec, slot)
        assert report_of(contract, publisher, slot)["quote"] == spec.quote


def test_commitment_binds_the_reporter_and_the_bounty(direct_vm, direct_deploy, actors):
    publisher, reporter, copier = actors[0], actors[1], actors[2]
    contract = _setup(direct_vm, direct_deploy, actors)
    original = Spec("alpha", reporter)
    stolen_hash = original.seal(publisher)
    # A competitor who copies a sealed hash cannot reveal it: the reporter address is inside.
    deposit(contract, direct_vm, copier, BOND)
    direct_vm.sender = copier
    assert contract.commit_report(addr(publisher), BOUNTY_ID, stolen_hash) == 0
    direct_vm.warp(at(SEAL_BY))
    direct_vm.sender = copier
    with direct_vm.expect_revert("does not match the sealed commitment"):
        contract.reveal_report(addr(publisher), BOUNTY_ID, 0, original.quote, original.claim, original.salt)
    # The bounty key is inside as well.
    assert original.seal(publisher, "B-001") != original.seal(publisher, "B-002")
    assert original.seal(publisher) != original.seal(actors[5])


def test_client_commitment_matches_the_contract_for_edge_text(direct_vm, direct_deploy, actors):
    publisher, reporter = actors[0], actors[1]
    contract = _setup(direct_vm, direct_deploy, actors)
    quote = "A member\u2019s borrowing limit is set out in Section 6 \u2014 \u00e9\u4e2d\u6587 and more"
    claim = "MARK-EDGE multi\nline   claim with tabs\t and unicode \u00e9\u4e2d\u6587\U0001f600 ok"
    salt = "Zx-_.~" + "q" * 20
    value = client_commitment(addr(publisher), BOUNTY_ID, addr(reporter), 0, quote, claim, salt)
    deposit(contract, direct_vm, reporter, BOND)
    direct_vm.sender = reporter
    contract.commit_report(addr(publisher), BOUNTY_ID, value)
    direct_vm.warp(at(SEAL_BY))
    contract.reveal_report(addr(publisher), BOUNTY_ID, 0, quote, claim, salt)
    stored = report_of(contract, publisher, 0)
    assert stored["status"] == "revealed"
    assert stored["claim"] == " ".join(claim.split())


def test_sixteen_reports_fill_a_maximum_bounty(direct_vm, direct_deploy, actors):
    publisher = actors[0]
    contract = _setup(direct_vm, direct_deploy, actors, max_reports=16)
    reporters = actors[1:17]
    for position, who in enumerate(reporters):
        assert commit(contract, direct_vm, publisher, Spec(f"r{position}", who)) == position
    assert bounty_of(contract, publisher)["report_count"] == 16
    extra = actors[17]
    deposit(contract, direct_vm, extra, BOND)
    direct_vm.sender = extra
    with direct_vm.expect_revert("Bounty is full"):
        contract.commit_report(addr(publisher), BOUNTY_ID, Spec("late", extra).seal(publisher))
    check_books(contract, actors[:18], [(publisher, BOUNTY_ID)])
