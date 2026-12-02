"""Payout math, forfeiture, finalization timing and the books."""

import pytest

from tests.direct.support import (
    BOND, BOUNTY_ID, NOW_TS, POOL, Q_DVD, Q_LOAN, Q_XREF, REVEAL_BY, REVIEW_BY, SEAL_BY, UNIT,
    WEIGHTS, Spec, addr, at, bounty_of, check_books, credit, deploy, finalize, finding, report_of,
    run_to_triage, triage,
)


def _settle(direct_vm, direct_deploy, actors, specs, *, triage_all=True, **bounty_kwargs):
    publisher = actors[0]
    contract = deploy(direct_vm, direct_deploy)
    slots = run_to_triage(contract, direct_vm, publisher, specs, **bounty_kwargs)
    if triage_all:
        for index in sorted(slots.values()):
            if report_of(contract, publisher, index)["status"] == "revealed":
                triage(contract, direct_vm, publisher, index)
    return contract, publisher, slots


@pytest.mark.parametrize("severity", ["low", "medium", "high", "critical"])
def test_a_single_finding_is_paid_its_tier_and_the_rest_returns_to_the_publisher(
    direct_vm, direct_deploy, actors, severity
):
    spec = Spec("alpha", actors[1], finding(severity=severity))
    contract, publisher, _ = _settle(direct_vm, direct_deploy, actors, [spec])
    finalize(contract, direct_vm, actors[9], publisher)
    expected = UNIT * WEIGHTS[severity]
    bounty = bounty_of(contract, publisher)
    assert bounty["paid_wei"] == expected and bounty["returned_wei"] == POOL - expected
    assert credit(contract, actors[1]) == BOND + expected
    assert credit(contract, publisher) == POOL - expected
    assert report_of(contract, publisher, 0)["payout_wei"] == expected
    assert report_of(contract, publisher, 0)["outcome"] == "valid_paid"
    check_books(contract, actors[:3], [(publisher, BOUNTY_ID)])


def test_every_non_paying_outcome_settles_its_bond_correctly(direct_vm, direct_deploy, actors):
    specs = [
        Spec("alpha", actors[1], "valid_high"),
        Spec("bravo", actors[2], "dup0", quote=Q_LOAN),
        Spec("charlie", actors[3], "invalid", quote=Q_XREF),
        Spec("delta", actors[4], "injection", quote=Q_DVD),
        Spec("echo", actors[5], "valid_low", quote="A sentence that is nowhere in the brief."),
        Spec("foxtrot", actors[6], "valid_low", reveal=False),
        Spec("golf", actors[7], "unclear"),
    ]
    contract, publisher, slots = _settle(direct_vm, direct_deploy, actors, specs)
    assert [report_of(contract, publisher, i)["status"] for i in range(7)] == [
        "valid", "duplicate", "invalid", "rejected", "rejected", "committed", "revealed"]
    direct_vm.warp(at(REVIEW_BY))
    finalize(contract, direct_vm, actors[9], publisher)
    outcomes = [report_of(contract, publisher, i)["outcome"] for i in range(7)]
    assert outcomes == [
        "valid_paid", "duplicate_bond_refunded", "invalid_bond_forfeited",
        "rejected_bond_forfeited", "rejected_bond_forfeited", "unrevealed_bond_forfeited",
        "unscreened_bond_refunded"]
    assert report_of(contract, publisher, 6)["status"] == "unscreened"
    forfeited = 4 * BOND  # invalid, injection, bad quote, unrevealed
    nominal = UNIT * WEIGHTS["high"]
    bounty = bounty_of(contract, publisher)
    assert bounty["forfeited_wei"] == forfeited and bounty["paid_wei"] == nominal
    assert bounty["returned_wei"] == POOL + forfeited - nominal
    assert credit(contract, actors[1]) == BOND + nominal
    assert credit(contract, actors[2]) == BOND      # duplicate: refunded, paid nothing
    for loser in (3, 4, 5, 6):
        assert credit(contract, actors[loser]) == 0
    assert credit(contract, actors[7]) == BOND      # unscreened: refunded
    assert credit(contract, publisher) == POOL + forfeited - nominal
    accounting = check_books(contract, actors[:10], [(publisher, BOUNTY_ID)])
    assert accounting["total_locked_pools"] == 0 and accounting["total_locked_bonds"] == 0


def test_a_withdrawn_report_leaves_no_bond_behind(direct_vm, direct_deploy, actors):
    publisher = actors[0]
    contract = deploy(direct_vm, direct_deploy)
    spec = Spec("alpha", actors[1], "valid_high")
    ghost = Spec("ghost", actors[2], "valid_low", quote=Q_LOAN)
    from tests.direct.support import open_bounty, commit, reveal, serve
    open_bounty(contract, direct_vm, publisher)
    direct_vm.warp(at(NOW_TS + 30))
    commit(contract, direct_vm, publisher, ghost)
    commit(contract, direct_vm, publisher, spec)
    direct_vm.sender = actors[2]
    contract.withdraw_report(addr(publisher), BOUNTY_ID, 0)
    direct_vm.warp(at(SEAL_BY))
    reveal(contract, direct_vm, publisher, spec, 1)
    serve(direct_vm, [spec])
    direct_vm.warp(at(REVEAL_BY))
    triage(contract, direct_vm, publisher, 1)
    finalize(contract, direct_vm, actors[9], publisher)
    assert report_of(contract, publisher, 0)["outcome"] == "withdrawn_bond_refunded"
    assert credit(contract, actors[2]) == BOND  # refunded exactly once
    assert bounty_of(contract, publisher)["forfeited_wei"] == 0
    check_books(contract, actors[:4], [(publisher, BOUNTY_ID)])


def test_a_short_pool_scales_every_payout_pro_rata(direct_vm, direct_deploy, actors):
    pool = 15 * UNIT
    specs = [Spec("alpha", actors[1], "valid_critical", quote=Q_LOAN),
             Spec("bravo", actors[2], "valid_critical", quote=Q_XREF),
             Spec("charlie", actors[3], "valid_critical", quote=Q_DVD)]
    contract, publisher, _ = _settle(direct_vm, direct_deploy, actors, specs, pool=pool)
    plan = contract.get_payout_plan(addr(publisher), BOUNTY_ID)
    assert plan["scaled"] and plan["nominal_total_wei"] == 45 * UNIT and plan["payable_wei"] == pool
    finalize(contract, direct_vm, actors[9], publisher)
    for position in (1, 2, 3):
        assert credit(contract, actors[position]) == BOND + 5 * UNIT
    bounty = bounty_of(contract, publisher)
    assert bounty["settlement"] == "paid_unique_findings_scaled"
    assert bounty["paid_wei"] == pool and bounty["returned_wei"] == 0
    assert credit(contract, publisher) == 0
    check_books(contract, actors[:5], [(publisher, BOUNTY_ID)])


def test_scaling_never_pays_more_than_the_pool_and_leaves_only_rounding_dust(
    direct_vm, direct_deploy, actors
):
    unit = 10**13 + 3
    pool = 15 * unit + 7
    specs = [Spec("alpha", actors[1], "valid_critical", quote=Q_LOAN),
             Spec("bravo", actors[2], "valid_high", quote=Q_XREF),
             Spec("charlie", actors[3], "valid_medium", quote=Q_DVD)]
    contract, publisher, _ = _settle(direct_vm, direct_deploy, actors, specs, unit=unit, pool=pool,
                                     bond=10**14)
    finalize(contract, direct_vm, actors[9], publisher)
    bounty = bounty_of(contract, publisher)
    nominal = [15 * unit, 7 * unit, 3 * unit]
    payouts = [report_of(contract, publisher, i)["payout_wei"] for i in range(3)]
    assert payouts == [n * pool // sum(nominal) for n in nominal]
    assert sum(payouts) == bounty["paid_wei"] <= pool
    assert bounty["returned_wei"] == pool - sum(payouts)
    assert 0 <= bounty["returned_wei"] < len(payouts)  # flooring leaves less than one wei each
    assert credit(contract, publisher) == bounty["returned_wei"]
    check_books(contract, actors[:5], [(publisher, BOUNTY_ID)])


def test_forfeited_bonds_enlarge_the_pool_that_scaled_payouts_draw_on(
    direct_vm, direct_deploy, actors
):
    pool = 15 * UNIT
    specs = [Spec("alpha", actors[1], "valid_critical", quote=Q_LOAN),
             Spec("bravo", actors[2], "valid_critical", quote=Q_XREF),
             Spec("charlie", actors[3], "invalid", quote=Q_DVD)]
    contract, publisher, _ = _settle(direct_vm, direct_deploy, actors, specs, pool=pool)
    finalize(contract, direct_vm, actors[9], publisher)
    payable = pool + BOND
    paid = report_of(contract, publisher, 0)["payout_wei"]
    assert paid == 15 * UNIT * payable // (30 * UNIT)
    assert bounty_of(contract, publisher)["paid_wei"] == 2 * paid
    check_books(contract, actors[:5], [(publisher, BOUNTY_ID)])


def test_unspent_pool_and_forfeits_return_to_the_publisher_when_nothing_is_valid(
    direct_vm, direct_deploy, actors
):
    specs = [Spec("alpha", actors[1], "invalid"), Spec("bravo", actors[2], "injection", quote=Q_LOAN)]
    contract, publisher, _ = _settle(direct_vm, direct_deploy, actors, specs)
    finalize(contract, direct_vm, actors[9], publisher)
    bounty = bounty_of(contract, publisher)
    assert bounty["settlement"] == "no_valid_finding_pool_returned"
    assert bounty["paid_wei"] == 0 and bounty["returned_wei"] == POOL + 2 * BOND
    assert credit(contract, publisher) == POOL + 2 * BOND
    assert contract.get_standing(addr(publisher))["bounties_unpaid"] == 1
    check_books(contract, actors[:4], [(publisher, BOUNTY_ID)])


def test_finalization_timing_rules(direct_vm, direct_deploy, actors):
    spec = Spec("alpha", actors[1], "valid_high")
    contract, publisher, _ = _settle(direct_vm, direct_deploy, actors, [spec], triage_all=False)
    direct_vm.warp(at(REVEAL_BY - 1))
    with direct_vm.expect_revert("Reveal window has not closed"):
        finalize(contract, direct_vm, actors[9], publisher)
    direct_vm.warp(at(REVEAL_BY))
    with direct_vm.expect_revert("Triage is still in progress"):
        finalize(contract, direct_vm, actors[9], publisher)
    triage(contract, direct_vm, publisher, 0)
    finalize(contract, direct_vm, actors[9], publisher)  # no waiting once everything is settled
    with direct_vm.expect_revert("Bounty is not open"):
        finalize(contract, direct_vm, actors[9], publisher)
    with direct_vm.expect_revert("Triage window is not open"):
        triage(contract, direct_vm, publisher, 0)


def test_after_the_review_deadline_untriaged_reports_are_unscreened_and_refunded(
    direct_vm, direct_deploy, actors
):
    specs = [Spec("alpha", actors[1], "valid_high"),
             Spec("bravo", actors[2], "valid_low", quote=Q_XREF)]
    contract, publisher, _ = _settle(direct_vm, direct_deploy, actors, specs, triage_all=False)
    triage(contract, direct_vm, publisher, 0)
    direct_vm.warp(at(REVIEW_BY))
    finalize(contract, direct_vm, actors[9], publisher)
    assert report_of(contract, publisher, 0)["status"] == "valid"
    second = report_of(contract, publisher, 1)
    assert second["status"] == "unscreened" and second["reason"] == "not_triaged_before_review_deadline"
    assert credit(contract, actors[2]) == BOND
    assert credit(contract, actors[1]) == BOND + UNIT * 7


def test_anyone_may_finalize_and_nobody_gains_by_doing_so(direct_vm, direct_deploy, actors):
    spec = Spec("alpha", actors[1], "valid_medium")
    contract, publisher, _ = _settle(direct_vm, direct_deploy, actors, [spec])
    before = [credit(contract, a) for a in actors[:12]]
    finalize(contract, direct_vm, actors[11], publisher)
    after = [credit(contract, a) for a in actors[:12]]
    changed = {i for i, (b, a) in enumerate(zip(before, after)) if b != a}
    assert changed == {0, 1}  # only the publisher and the reporter
    assert credit(contract, actors[11]) == 0


def test_the_projection_before_finalization_equals_the_final_record(direct_vm, direct_deploy, actors):
    specs = [
        Spec("alpha", actors[1], "valid_high"),
        Spec("bravo", actors[2], "dup0", quote=Q_LOAN),
        Spec("charlie", actors[3], "invalid", quote=Q_XREF),
        Spec("delta", actors[4], "valid_low", quote=Q_DVD, reveal=False),
    ]
    contract, publisher, _ = _settle(direct_vm, direct_deploy, actors, specs)
    projected = contract.get_payout_plan(addr(publisher), BOUNTY_ID)
    assert projected["projected"] is True
    finalize(contract, direct_vm, actors[9], publisher)
    final = contract.get_payout_plan(addr(publisher), BOUNTY_ID)
    assert final["projected"] is False
    for key in ("entries", "payable_wei", "nominal_total_wei", "scaled", "paid_wei",
                "leftover_wei", "forfeited_wei", "refunded_wei"):
        assert projected[key] == final[key], key
    bounty = bounty_of(contract, publisher)
    assert final["paid_wei"] == bounty["paid_wei"] and final["leftover_wei"] == bounty["returned_wei"]
    for entry in final["entries"]:
        assert entry["payout_wei"] == report_of(contract, publisher, entry["index"])["payout_wei"]


def test_the_bundle_read_agrees_with_the_individual_views(direct_vm, direct_deploy, actors):
    specs = [Spec("alpha", actors[1], "valid_high"), Spec("bravo", actors[2], "dup0", quote=Q_LOAN)]
    contract, publisher, _ = _settle(direct_vm, direct_deploy, actors, specs)
    finalize(contract, direct_vm, actors[9], publisher)
    bundle = contract.get_bounty_bundle(addr(publisher), BOUNTY_ID)
    assert bundle["bounty"] == bounty_of(contract, publisher)
    assert bundle["reports"] == [report_of(contract, publisher, i) for i in range(2)]
    assert bundle["plan"] == contract.get_payout_plan(addr(publisher), BOUNTY_ID)


def test_standing_counters_after_a_mixed_bounty(direct_vm, direct_deploy, actors):
    specs = [
        Spec("alpha", actors[1], "valid_high"),
        Spec("bravo", actors[2], "dup0", quote=Q_LOAN),
        Spec("charlie", actors[3], "invalid", quote=Q_XREF),
        Spec("delta", actors[4], "injection", quote=Q_DVD),
        Spec("echo", actors[5], "valid_low", reveal=False),
        Spec("foxtrot", actors[6], "unclear"),
    ]
    contract, publisher, _ = _settle(direct_vm, direct_deploy, actors, specs)
    direct_vm.warp(at(REVIEW_BY))
    finalize(contract, direct_vm, actors[9], publisher)
    nominal = UNIT * 7

    def standing(who):
        return contract.get_standing(addr(who))

    assert standing(actors[1])["reports_valid"] == 1 and standing(actors[1])["earned_wei"] == nominal
    assert standing(actors[2])["reports_duplicate"] == 1 and standing(actors[2])["earned_wei"] == 0
    assert standing(actors[3])["reports_invalid"] == 1
    assert standing(actors[3])["bonds_forfeited_wei"] == BOND
    assert standing(actors[4])["reports_rejected"] == 1
    assert standing(actors[5])["reports_unrevealed"] == 1 and standing(actors[5])["reports_revealed"] == 0
    assert standing(actors[6])["reports_unscreened"] == 1
    owner = standing(publisher)
    assert owner["bounties_paid"] == 1 and owner["reports_received"] == 6
    assert owner["valid_received"] == 1 and owner["paid_out_wei"] == nominal
    assert owner["returned_wei"] == POOL + 3 * BOND - nominal
    assert owner["pool_escrowed_wei"] == POOL


def test_everyone_can_withdraw_exactly_what_they_are_owed_and_the_log_matches(
    direct_vm, direct_deploy, actors
):
    specs = [Spec("alpha", actors[1], "valid_high"),
             Spec("bravo", actors[2], "dup0", quote=Q_LOAN),
             Spec("charlie", actors[3], "invalid", quote=Q_XREF)]
    contract, publisher, _ = _settle(direct_vm, direct_deploy, actors, specs)
    finalize(contract, direct_vm, actors[9], publisher)
    owed = {who: credit(contract, who) for who in (publisher, actors[1], actors[2], actors[3])}
    for who, amount in owed.items():
        direct_vm.sender = who
        if amount:
            contract.withdraw_credit()
            assert credit(contract, who) == 0
        else:
            with direct_vm.expect_revert("No available credit"):
                contract.withdraw_credit()
    log = contract.list_transfers(0, 20)
    assert {e["recipient"].lower(): e["amount_wei"] for e in log["entries"]} == {
        addr(w): a for w, a in owed.items() if a}
    accounting = check_books(contract, actors[:10])
    assert accounting["total_credits"] == 0 and accounting["total_deposited"] > 0
    assert accounting["total_withdrawn"] == accounting["total_deposited"]


def test_a_finalized_bounty_cannot_be_reopened_or_changed(direct_vm, direct_deploy, actors):
    spec = Spec("alpha", actors[1], "valid_high")
    contract, publisher, _ = _settle(direct_vm, direct_deploy, actors, [spec])
    finalize(contract, direct_vm, actors[9], publisher)
    snapshot = bounty_of(contract, publisher)
    direct_vm.sender = publisher
    with direct_vm.expect_revert("cannot be cancelled"):
        contract.cancel_bounty(BOUNTY_ID)
    direct_vm.sender = actors[1]
    with direct_vm.expect_revert("No sealed report to withdraw"):
        contract.withdraw_report(addr(publisher), BOUNTY_ID, 0)
    with direct_vm.expect_revert("Reveal window is not open"):
        contract.reveal_report(addr(publisher), BOUNTY_ID, 0, spec.quote, spec.claim, spec.salt)
    assert bounty_of(contract, publisher) == snapshot


def test_a_pool_that_exactly_covers_the_rewards_is_not_scaled(direct_vm, direct_deploy, actors):
    """Nominal rewards equal to the payable pool is the boundary between paid in full and scaled."""
    spec = Spec("alpha", actors[1], "valid_critical")
    contract, publisher, _ = _settle(direct_vm, direct_deploy, actors, [spec], pool=15 * UNIT)
    plan = contract.get_payout_plan(addr(publisher), BOUNTY_ID)
    assert plan["nominal_total_wei"] == plan["payable_wei"] == 15 * UNIT
    assert plan["scaled"] is False
    finalize(contract, direct_vm, actors[9], publisher)
    bounty = bounty_of(contract, publisher)
    assert bounty["settlement"] == "paid_unique_findings"
    assert bounty["paid_wei"] == 15 * UNIT and bounty["returned_wei"] == 0
    assert credit(contract, publisher) == 0
