"""Normal, end-to-end behavior of a Gadfly bounty."""

import pytest

from tests.direct.support import (
    BOND, BOUNTY_ID, BRIEF, BRIEF_HASH, MIN_BOND, MIN_UNIT, NOW_TS, POOL, Q_LIMIT, Q_LOAN,
    Q_XREF, REVEAL_BY, REVIEW_BY, SEAL_BY, UNIT, WEIGHTS, Spec, addr, at, bounty_of, check_books,
    commit, credit, deploy, deposit, finalize, open_bounty, report_of, run_to_triage, triage,
)


def test_info_reports_the_deployed_rules(direct_vm, direct_deploy):
    contract = deploy(direct_vm, direct_deploy)
    info = contract.get_info()
    assert info["name"] == "Gadfly"
    assert info["version"] == "1.0.0"
    assert info["min_unit_wei"] == MIN_UNIT
    assert info["min_bond_wei"] == MIN_BOND
    assert info["severity_weights"] == WEIGHTS
    assert info["max_reports_limit"] == 16
    assert info["max_reports_per_reporter"] == 3
    assert info["minimum_confidence"] == 80
    assert info["max_review_calls_per_report"] == 8
    assert info["max_semantic_assessments_per_report"] == 3
    assert "emits no transfers" in info["settlement_model"]


def test_full_bounty_pays_unique_findings_and_refunds_duplicates(
    direct_vm, direct_deploy, actors
):
    publisher, a, b, c, d = actors[0], actors[1], actors[2], actors[3], actors[4]
    alpha = Spec("alpha", a, "valid_high")
    bravo = Spec("bravo", b, "dup0", quote=Q_LOAN)
    charlie = Spec("charlie", c, "valid_low", quote=Q_XREF)
    delta = Spec("delta", d, "invalid", quote=Q_LIMIT)
    specs = [alpha, bravo, charlie, delta]
    contract = deploy(direct_vm, direct_deploy)
    run_to_triage(contract, direct_vm, publisher, specs)
    for index in range(4):
        triage(contract, direct_vm, publisher, index, caller=actors[9])
    assert report_of(contract, publisher, 0)["status"] == "valid"
    assert report_of(contract, publisher, 0)["severity"] == "high"
    assert report_of(contract, publisher, 1)["status"] == "duplicate"
    assert report_of(contract, publisher, 1)["duplicate_of"] == 0
    assert report_of(contract, publisher, 2)["status"] == "valid"
    assert report_of(contract, publisher, 2)["severity"] == "low"
    assert report_of(contract, publisher, 3)["status"] == "invalid"

    finalize(contract, direct_vm, actors[9], publisher)
    bounty = bounty_of(contract, publisher)
    assert bounty["status"] == "finalized"
    assert bounty["settlement"] == "paid_unique_findings"
    nominal = UNIT * WEIGHTS["high"] + UNIT * WEIGHTS["low"]
    assert bounty["paid_wei"] == nominal
    assert bounty["forfeited_wei"] == BOND
    assert bounty["returned_wei"] == POOL + BOND - nominal
    assert credit(contract, a) == BOND + UNIT * 7
    assert credit(contract, b) == BOND
    assert credit(contract, c) == BOND + UNIT
    assert credit(contract, d) == 0
    assert credit(contract, publisher) == POOL + BOND - nominal
    accounting = check_books(contract, actors[:10], [(publisher, BOUNTY_ID)])
    assert accounting["total_locked_pools"] == 0
    assert accounting["total_locked_bonds"] == 0


@pytest.mark.parametrize(
    "overrides,message",
    [
        ({"bounty_id": ""}, "Invalid bounty id"),
        ({"bounty_id": "has space"}, "Invalid bounty id"),
        ({"bounty_id": "x" * 65}, "Invalid bounty id"),
        ({"title": "   "}, "Invalid title"),
        ({"title": "t" * 121}, "Invalid title"),
        ({"summary": ""}, "Invalid summary"),
        ({"summary": "s" * 601}, "Invalid summary"),
        ({"url": "http://briefs.example.org/a.md"}, "Invalid HTTPS URL"),
        ({"url": "https://user:pw@briefs.example.org/a.md"}, "Invalid HTTPS URL"),
        ({"url": "https://briefs.example.org:8443/a.md"}, "Invalid HTTPS URL"),
        ({"url": "https://briefs.example.org/a.md#frag"}, "Invalid HTTPS URL"),
        ({"url": "https://localhost/a.md"}, "Local URL target"),
        ({"url": "https://printer.local/a.md"}, "Local URL target"),
        ({"url": "https://10.0.0.1/a.md"}, "IP-literal URL target"),
        ({"url": "https://nodots/a.md"}, "Invalid HTTPS hostname"),
        ({"brief_hash": "0x1234"}, "Invalid SHA-256"),
        ({"brief_hash": "z" * 66}, "Invalid SHA-256"),
        ({"brief_bytes": 0}, "Invalid brief size"),
        ({"brief_bytes": 12_001}, "Invalid brief size"),
        ({"unit": MIN_UNIT - 1}, "Reward unit below minimum"),
        ({"pool": 15 * UNIT - 1, "fund": True}, "Pool cannot pay one critical finding"),
        ({"bond": MIN_BOND - 1}, "Invalid bond"),
        ({"bond": POOL + 1}, "Invalid bond"),
        ({"max_reports": 0}, "Invalid report capacity"),
        ({"max_reports": 17}, "Invalid report capacity"),
        ({"seal_by": NOW_TS + 60}, "Invalid sealing deadline"),
        ({"seal_by": NOW_TS + 31 * 24 * 3600}, "Invalid sealing deadline"),
        ({"reveal_by": SEAL_BY + 60}, "Invalid reveal deadline"),
        ({"reveal_by": SEAL_BY + 8 * 24 * 3600}, "Invalid reveal deadline"),
    ],
)
def test_open_bounty_rejects_invalid_parameters(direct_vm, direct_deploy, actors, overrides, message):
    publisher = actors[0]
    contract = deploy(direct_vm, direct_deploy)
    kwargs = dict(overrides)
    bounty_id = kwargs.pop("bounty_id", BOUNTY_ID)
    pool = kwargs.get("pool", POOL)
    deposit(contract, direct_vm, publisher, pool)
    kwargs["fund"] = False
    with direct_vm.expect_revert(message):
        open_bounty(contract, direct_vm, publisher, bounty_id, **kwargs)
    assert contract.get_bounty_count() == 0
    assert credit(contract, publisher) == pool
    assert contract.get_accounting()["total_locked_pools"] == 0


def test_open_bounty_needs_credit_and_unique_id(direct_vm, direct_deploy, actors):
    publisher, other = actors[0], actors[1]
    contract = deploy(direct_vm, direct_deploy)
    with direct_vm.expect_revert("Insufficient available credit"):
        open_bounty(contract, direct_vm, publisher, fund=False)
    open_bounty(contract, direct_vm, publisher)
    assert credit(contract, publisher) == 0
    with direct_vm.expect_revert("Duplicate bounty id"):
        open_bounty(contract, direct_vm, publisher)
    # The same id under another publisher is a different bounty.
    open_bounty(contract, direct_vm, other)
    assert contract.get_bounty_count() == 2
    check_books(contract, actors[:3], [(publisher, BOUNTY_ID), (other, BOUNTY_ID)])


def test_open_bounty_stores_everything_it_was_given(direct_vm, direct_deploy, actors):
    publisher = actors[0]
    contract = deploy(direct_vm, direct_deploy)
    open_bounty(contract, direct_vm, publisher, title="  Lending   policy  ", max_reports=5)
    bounty = bounty_of(contract, publisher)
    assert bounty["title"] == "Lending policy"
    assert bounty["publisher"].lower() == addr(publisher)
    assert bounty["brief_hash"] == BRIEF_HASH
    assert bounty["brief_bytes"] == len(BRIEF)
    assert bounty["unit_wei"] == UNIT and bounty["pool_wei"] == POOL and bounty["bond_wei"] == BOND
    assert bounty["max_reports"] == 5 and bounty["report_count"] == 0
    assert (bounty["seal_by"], bounty["reveal_by"], bounty["review_by"]) == (
        SEAL_BY, REVEAL_BY, REVIEW_BY)
    assert bounty["status"] == "open" and not bounty["brief_mirrored"]
    assert contract.get_accounting()["total_locked_pools"] == POOL


def test_unknown_bounty_and_report_revert(direct_vm, direct_deploy, actors):
    publisher = actors[0]
    contract = deploy(direct_vm, direct_deploy)
    with direct_vm.expect_revert("Bounty not found"):
        contract.get_bounty(addr(publisher), "nope")
    open_bounty(contract, direct_vm, publisher)
    with direct_vm.expect_revert("Report not found"):
        contract.get_report(addr(publisher), BOUNTY_ID, 0)
    with direct_vm.expect_revert("Invalid publisher"):
        contract.get_bounty("not-an-address", BOUNTY_ID)


def test_cancel_is_publisher_only_and_only_before_any_report(direct_vm, direct_deploy, actors):
    publisher, reporter = actors[0], actors[1]
    contract = deploy(direct_vm, direct_deploy)
    open_bounty(contract, direct_vm, publisher)
    direct_vm.sender = reporter
    with direct_vm.expect_revert("Bounty not found"):
        contract.cancel_bounty(BOUNTY_ID)
    direct_vm.sender = publisher
    contract.cancel_bounty(BOUNTY_ID)
    bounty = bounty_of(contract, publisher)
    assert bounty["status"] == "cancelled" and bounty["returned_wei"] == POOL
    assert bounty["settlement"] == "cancelled_before_any_report"
    assert credit(contract, publisher) == POOL
    with direct_vm.expect_revert("cannot be cancelled"):
        contract.cancel_bounty(BOUNTY_ID)
    check_books(contract, actors[:3], [(publisher, BOUNTY_ID)])
    assert contract.get_standing(addr(publisher))["bounties_cancelled"] == 1

    open_bounty(contract, direct_vm, publisher, "B-002")
    direct_vm.warp(at(NOW_TS + 5))
    commit(contract, direct_vm, publisher, Spec("alpha", reporter), "B-002")
    direct_vm.sender = publisher
    with direct_vm.expect_revert("cannot be cancelled"):
        contract.cancel_bounty("B-002")


def test_cancelled_bounty_accepts_nothing_further(direct_vm, direct_deploy, actors):
    publisher, reporter = actors[0], actors[1]
    contract = deploy(direct_vm, direct_deploy)
    open_bounty(contract, direct_vm, publisher)
    direct_vm.sender = publisher
    contract.cancel_bounty(BOUNTY_ID)
    direct_vm.warp(at(NOW_TS + 5))
    spec = Spec("alpha", reporter)
    deposit(contract, direct_vm, reporter, BOND)
    direct_vm.sender = reporter
    with direct_vm.expect_revert("Sealing is closed"):
        contract.commit_report(addr(publisher), BOUNTY_ID, spec.seal(publisher))
    direct_vm.warp(at(REVEAL_BY))
    with direct_vm.expect_revert("Bounty is not open"):
        contract.finalize_bounty(addr(publisher), BOUNTY_ID)
    with direct_vm.expect_revert("Bounty is not open"):
        contract.mirror_brief(addr(publisher), BOUNTY_ID, BRIEF.decode())


def test_bounty_without_reports_finalizes_after_reveal_and_returns_the_pool(
    direct_vm, direct_deploy, actors
):
    publisher = actors[0]
    contract = deploy(direct_vm, direct_deploy)
    open_bounty(contract, direct_vm, publisher)
    with direct_vm.expect_revert("Reveal window has not closed"):
        finalize(contract, direct_vm, actors[5], publisher)
    direct_vm.warp(at(REVEAL_BY))
    finalize(contract, direct_vm, actors[5], publisher)
    bounty = bounty_of(contract, publisher)
    assert bounty["settlement"] == "no_valid_finding_pool_returned"
    assert credit(contract, publisher) == POOL
    standing = contract.get_standing(addr(publisher))
    assert standing["bounties_unpaid"] == 1 and standing["bounties_paid"] == 0
    with direct_vm.expect_revert("Bounty is not open"):
        finalize(contract, direct_vm, actors[5], publisher)
    check_books(contract, actors[:6], [(publisher, BOUNTY_ID)])


def test_credit_withdrawal_is_caller_owned_logged_and_cleared_first(
    direct_vm, direct_deploy, actors
):
    owner, other = actors[0], actors[1]
    contract = deploy(direct_vm, direct_deploy)
    deposit(contract, direct_vm, owner, 5 * 10**14)
    direct_vm.sender = other
    with direct_vm.expect_revert("No available credit"):
        contract.withdraw_credit()
    assert credit(contract, owner) == 5 * 10**14
    direct_vm.warp(at(NOW_TS + 77))
    direct_vm.sender = owner
    contract.withdraw_credit()
    assert credit(contract, owner) == 0
    accounting = contract.get_accounting()
    assert accounting["total_credits"] == 0 and accounting["conserved"]
    assert accounting["total_deposited"] == accounting["total_withdrawn"] == 5 * 10**14
    assert accounting["transfer_count"] == 1
    log = contract.list_transfers(0, 10)
    assert log["total"] == 1 and not log["has_more"]
    entry = log["entries"][0]
    assert entry["recipient"].lower() == addr(owner)
    assert entry["amount_wei"] == 5 * 10**14 and entry["sequence"] == 0
    assert entry["at"] == NOW_TS + 77
    with direct_vm.expect_revert("No available credit"):
        contract.withdraw_credit()


def test_transfer_log_is_newest_first_and_paginated(direct_vm, direct_deploy, actors):
    contract = deploy(direct_vm, direct_deploy)
    for position in range(5):
        deposit(contract, direct_vm, actors[position], (position + 1) * 10**14)
        direct_vm.sender = actors[position]
        contract.withdraw_credit()
    page = contract.list_transfers(0, 2)
    assert [e["sequence"] for e in page["entries"]] == [4, 3] and page["has_more"]
    page = contract.list_transfers(2, 2)
    assert [e["sequence"] for e in page["entries"]] == [2, 1] and page["has_more"]
    page = contract.list_transfers(4, 50)
    assert [e["sequence"] for e in page["entries"]] == [0] and not page["has_more"]
    assert [e["amount_wei"] for e in contract.list_transfers(0, 99)["entries"]] == [
        5 * 10**14, 4 * 10**14, 3 * 10**14, 2 * 10**14, 10**14]
    assert contract.list_transfers(9, 5)["entries"] == []
    assert contract.get_transfer_count() == 5


def test_zero_deposit_is_rejected(direct_vm, direct_deploy, actors):
    contract = deploy(direct_vm, direct_deploy)
    direct_vm.sender = actors[0]
    direct_vm.value = 0
    with direct_vm.expect_revert("Deposit must be positive"):
        contract.deposit_credit()
    assert contract.get_accounting()["total_credits"] == 0


def test_bounty_index_lists_newest_first_and_pages(direct_vm, direct_deploy, actors):
    contract = deploy(direct_vm, direct_deploy)
    for position in range(5):
        open_bounty(contract, direct_vm, actors[position % 2], f"B-{position}")
    assert contract.get_bounty_count() == 5
    page = contract.list_bounties(0, 2)
    assert [e["bounty_id"] for e in page["entries"]] == ["B-4", "B-3"]
    assert page["total"] == 5 and page["has_more"]
    page = contract.list_bounties(3, 10)
    assert [e["bounty_id"] for e in page["entries"]] == ["B-1", "B-0"] and not page["has_more"]
    assert len(contract.list_bounties(0, 1000)["entries"]) == 5
    assert contract.list_bounties(7, 3)["entries"] == []
    first = contract.list_bounties(0, 1)["entries"][0]
    assert first["pool_wei"] == POOL and first["status"] == "open"


def test_standing_is_zero_for_strangers_and_tracks_publishers(direct_vm, direct_deploy, actors):
    publisher = actors[0]
    contract = deploy(direct_vm, direct_deploy)
    assert contract.get_standing(addr(actors[7]))["reports_committed"] == 0
    open_bounty(contract, direct_vm, publisher)
    standing = contract.get_standing(addr(publisher))
    assert standing["bounties_opened"] == 1 and standing["pool_escrowed_wei"] == POOL
    assert standing["owner"] == addr(publisher)
