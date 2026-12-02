"""Triage: ordering, verdict mapping, quote anchoring, faults, budgets and the on-chain mirror."""

import json

import pytest

from tests.direct.support import (
    BOND, BOUNTY_ID, BRIEF, BRIEF_TEXT, BRIEF_URL, NOW_TS, PROMPT_HEAD, Q_DVD, Q_LOAN, Q_XREF,
    REVEAL_BY, REVIEW_BY, Spec, addr, at, bounty_of, check_books, credit, deploy, finalize, finding,
    report_of, run_to_triage, serve, sha256_hex, triage,
)

RETRY = 60


def _one(direct_vm, direct_deploy, actors, verdict, **spec_kwargs):
    publisher = actors[0]
    contract = deploy(direct_vm, direct_deploy)
    spec = Spec("alpha", actors[1], verdict, **spec_kwargs)
    run_to_triage(contract, direct_vm, publisher, [spec])
    return contract, spec, publisher


def _flat(report):
    return (report["status"], report["severity"], report["attempts"], report["review_calls"],
            report["reason"])


# --------------------------------------------------------------------- ordering and window
def test_triage_is_only_open_inside_the_review_window(direct_vm, direct_deploy, actors):
    contract, spec, publisher = _one(direct_vm, direct_deploy, actors, "valid_high")
    direct_vm.warp(at(REVEAL_BY - 1))
    with direct_vm.expect_revert("Triage window is not open"):
        triage(contract, direct_vm, publisher, 0)
    direct_vm.warp(at(REVIEW_BY))
    with direct_vm.expect_revert("Triage window is not open"):
        triage(contract, direct_vm, publisher, 0)
    direct_vm.warp(at(REVIEW_BY - 1))
    triage(contract, direct_vm, publisher, 0)
    assert report_of(contract, publisher, 0)["status"] == "valid"


def test_reports_are_triaged_strictly_in_sealing_order_and_gaps_are_skipped(
    direct_vm, direct_deploy, actors
):
    publisher = actors[0]
    contract = deploy(direct_vm, direct_deploy)
    specs = [
        Spec("alpha", actors[1], "valid_high"),
        Spec("bravo", actors[2], "valid_low", quote=Q_XREF, reveal=False),
        Spec("charlie", actors[3], "valid_medium", quote=Q_LOAN),
        Spec("delta", actors[4], "valid_low", quote=Q_DVD),
    ]
    run_to_triage(contract, direct_vm, publisher, specs)
    queue = contract.get_triage_queue(addr(publisher), BOUNTY_ID)
    assert queue == {"next_index": 0, "pending": [0, 2, 3], "report_count": 4}
    with direct_vm.expect_revert("sealing order"):
        triage(contract, direct_vm, publisher, 2)
    triage(contract, direct_vm, publisher, 0)
    # The unrevealed slot 1 is skipped; slot 3 may not jump the queue.
    assert contract.get_triage_queue(addr(publisher), BOUNTY_ID)["next_index"] == 2
    with direct_vm.expect_revert("sealing order"):
        triage(contract, direct_vm, publisher, 3)
    with direct_vm.expect_revert("sealing order"):
        triage(contract, direct_vm, publisher, 1)
    with direct_vm.expect_revert("sealing order"):
        triage(contract, direct_vm, publisher, 0)
    triage(contract, direct_vm, publisher, 2)
    triage(contract, direct_vm, publisher, 3)
    assert contract.get_triage_queue(addr(publisher), BOUNTY_ID) == {
        "next_index": -1, "pending": [], "report_count": 4}
    with direct_vm.expect_revert("No report awaits triage"):
        triage(contract, direct_vm, publisher, 3)
    assert report_of(contract, publisher, 1)["status"] == "committed"


def test_anyone_can_triage_and_the_verdict_is_the_same(direct_vm, direct_deploy, actors):
    contract, spec, publisher = _one(direct_vm, direct_deploy, actors, "valid_high")
    triage(contract, direct_vm, publisher, 0, caller=actors[8])
    assert report_of(contract, publisher, 0)["status"] == "valid"


def test_nothing_to_triage_before_any_reveal(direct_vm, direct_deploy, actors):
    publisher = actors[0]
    contract = deploy(direct_vm, direct_deploy)
    spec = Spec("alpha", actors[1], reveal=False)
    run_to_triage(contract, direct_vm, publisher, [spec])
    with direct_vm.expect_revert("No report awaits triage"):
        triage(contract, direct_vm, publisher, 0)


# -------------------------------------------------------------------------- verdict mapping
@pytest.mark.parametrize(
    "verdict,expected",
    [
        ("valid_low", ("valid", "low", 1, 1, "")),
        ("valid_medium", ("valid", "medium", 1, 1, "")),
        ("valid_high", ("valid", "high", 1, 1, "")),
        ("valid_critical", ("valid", "critical", 1, 1, "")),
        ("invalid", ("invalid", "none", 1, 1, "")),
        ("injection", ("rejected", "none", 1, 1, "instruction_attempt")),
        ("unclear", ("revealed", "none", 1, 1, "")),
        ("low_confidence", ("revealed", "none", 1, 1, "")),
    ],
)
def test_each_model_verdict_maps_to_one_report_state(
    direct_vm, direct_deploy, actors, verdict, expected
):
    contract, spec, publisher = _one(direct_vm, direct_deploy, actors, verdict)
    triage(contract, direct_vm, publisher, 0)
    assert _flat(report_of(contract, publisher, 0)) == expected


def test_confidence_threshold_is_inclusive_at_eighty(direct_vm, direct_deploy, actors):
    contract, spec, publisher = _one(direct_vm, direct_deploy, actors,
                                     finding(confidence=80, severity="medium"))
    triage(contract, direct_vm, publisher, 0)
    report = report_of(contract, publisher, 0)
    assert report["status"] == "valid" and report["confidence"] == 80
    assert report["rationale"] == "The brief's own text shows the flaw."


def test_low_confidence_injection_flag_is_not_decisive(direct_vm, direct_deploy, actors):
    contract, spec, publisher = _one(direct_vm, direct_deploy, actors,
                                     finding(attempt="yes", confidence=79))
    triage(contract, direct_vm, publisher, 0)
    assert report_of(contract, publisher, 0)["status"] == "revealed"


def test_a_valid_verdict_requires_a_clean_instruction_attempt_answer(
    direct_vm, direct_deploy, actors
):
    contract, spec, publisher = _one(direct_vm, direct_deploy, actors,
                                     finding(attempt="unclear"))
    triage(contract, direct_vm, publisher, 0)
    assert report_of(contract, publisher, 0)["status"] == "revealed"


def test_an_invalid_verdict_does_not_need_a_clean_instruction_answer(
    direct_vm, direct_deploy, actors
):
    contract, spec, publisher = _one(direct_vm, direct_deploy, actors,
                                     finding("invalid", "none", attempt="unclear"))
    triage(contract, direct_vm, publisher, 0)
    assert report_of(contract, publisher, 0)["status"] == "invalid"


def test_sloppy_severity_and_pointer_are_ignored_for_a_non_valid_verdict(
    direct_vm, direct_deploy, actors
):
    contract, spec, publisher = _one(
        direct_vm, direct_deploy, actors,
        {"verdict": "invalid", "severity": "banana", "duplicate_of": 99,
         "instruction_attempt": "no", "confidence": 90, "rationale": "x"})
    triage(contract, direct_vm, publisher, 0)
    assert _flat(report_of(contract, publisher, 0))[:2] == ("invalid", "none")


def test_severity_is_case_insensitive_and_null_pointer_means_none(direct_vm, direct_deploy, actors):
    contract, spec, publisher = _one(
        direct_vm, direct_deploy, actors,
        {"verdict": "VALID", "severity": " High ", "duplicate_of": None,
         "instruction_attempt": "No", "confidence": 90, "rationale": "ok", "extra": [1, 2]})
    triage(contract, direct_vm, publisher, 0)
    assert _flat(report_of(contract, publisher, 0))[:2] == ("valid", "high")


def test_rationale_is_squashed_and_truncated(direct_vm, direct_deploy, actors):
    long = "word  \n" * 200
    contract, spec, publisher = _one(direct_vm, direct_deploy, actors,
                                     finding(rationale=long))
    triage(contract, direct_vm, publisher, 0)
    rationale = report_of(contract, publisher, 0)["rationale"]
    assert len(rationale) <= 300 and "\n" not in rationale and "  " not in rationale


@pytest.mark.parametrize(
    "broken",
    [
        {"verdict": "valid", "severity": "none", "duplicate_of": -1, "instruction_attempt": "no",
         "confidence": 90, "rationale": "valid needs a severity"},
        {"verdict": "valid", "severity": "urgent", "duplicate_of": -1, "instruction_attempt": "no",
         "confidence": 90, "rationale": "x"},
        {"verdict": "maybe", "severity": "none", "duplicate_of": -1, "instruction_attempt": "no",
         "confidence": 90, "rationale": "x"},
        {"verdict": "valid", "severity": "low", "duplicate_of": -1, "instruction_attempt": "sure",
         "confidence": 90, "rationale": "x"},
        {"verdict": "valid", "severity": "low", "duplicate_of": -1, "instruction_attempt": "no",
         "confidence": "90", "rationale": "x"},
        {"verdict": "valid", "severity": "low", "duplicate_of": -1, "instruction_attempt": "no",
         "confidence": True, "rationale": "x"},
        {"verdict": "valid", "severity": "low", "duplicate_of": -1, "instruction_attempt": "no",
         "confidence": 101, "rationale": "x"},
        {"verdict": "valid", "severity": "low", "duplicate_of": -1, "instruction_attempt": "no",
         "confidence": -1, "rationale": "x"},
        {"verdict": "valid", "severity": "low", "duplicate_of": -1, "instruction_attempt": "no",
         "confidence": 90, "rationale": 7},
        {"verdict": "valid", "severity": "low", "duplicate_of": "0", "instruction_attempt": "no",
         "confidence": 90, "rationale": "x"},
        {"verdict": "valid", "severity": "low", "duplicate_of": True, "instruction_attempt": "no",
         "confidence": 90, "rationale": "x"},
        {"verdict": "valid", "severity": "none", "duplicate_of": 0, "instruction_attempt": "no",
         "confidence": 90, "rationale": "no accepted report exists yet"},
        {"verdict": "valid", "severity": "low", "instruction_attempt": "no", "confidence": 90,
         "rationale": "missing key"},
        ["not", "an", "object"],
    ],
)
def test_malformed_model_output_is_a_charged_failure_and_never_a_verdict(
    direct_vm, direct_deploy, actors, broken
):
    contract, spec, publisher = _one(direct_vm, direct_deploy, actors, broken)
    triage(contract, direct_vm, publisher, 0)
    report = report_of(contract, publisher, 0)
    assert report["status"] == "revealed"
    assert report["attempts"] == 0 and report["review_calls"] == 1
    assert report["reason"] == "malformed_or_unavailable_model_output"
    assert report["retry_at"] == NOW_TS + 3600 + 3600 + RETRY  # REVEAL_BY + first cooldown


def test_a_missing_model_is_a_charged_failure_not_a_verdict(direct_vm, direct_deploy, actors):
    contract, spec, publisher = _one(direct_vm, direct_deploy, actors, "valid_high")
    direct_vm.clear_mocks()
    direct_vm.mock_web(BRIEF_URL, {"status": 200, "body": BRIEF})
    triage(contract, direct_vm, publisher, 0)
    report = report_of(contract, publisher, 0)
    assert report["status"] == "revealed" and report["review_calls"] == 1


# ------------------------------------------------------------------------------- dedupe
def test_a_duplicate_points_at_its_root_and_inherits_the_root_severity(
    direct_vm, direct_deploy, actors
):
    publisher = actors[0]
    contract = deploy(direct_vm, direct_deploy)
    specs = [
        Spec("alpha", actors[1], "valid_high"),
        Spec("bravo", actors[2], "dup0", quote=Q_LOAN),
        Spec("charlie", actors[3], "dup0", quote=Q_DVD),
    ]
    run_to_triage(contract, direct_vm, publisher, specs)
    for index in range(3):
        triage(contract, direct_vm, publisher, index)
    first, second, third = (report_of(contract, publisher, i) for i in range(3))
    assert first["status"] == "valid" and first["duplicate_of"] == -1
    for dup in (second, third):
        assert dup["status"] == "duplicate" and dup["duplicate_of"] == 0
        assert dup["severity"] == "high" and dup["attempts"] == 1


def test_a_duplicate_must_point_at_an_accepted_root_not_another_duplicate(
    direct_vm, direct_deploy, actors
):
    publisher = actors[0]
    contract = deploy(direct_vm, direct_deploy)
    specs = [
        Spec("alpha", actors[1], "valid_high"),
        Spec("bravo", actors[2], "dup0", quote=Q_LOAN),
        Spec("charlie", actors[3], "dup1", quote=Q_DVD),  # 1 is a duplicate, not a root
    ]
    run_to_triage(contract, direct_vm, publisher, specs)
    for index in range(3):
        triage(contract, direct_vm, publisher, index)
    third = report_of(contract, publisher, 2)
    assert third["status"] == "revealed" and third["attempts"] == 0
    assert third["reason"] == "malformed_or_unavailable_model_output"


def test_a_duplicate_of_a_rejected_or_invalid_report_is_malformed(direct_vm, direct_deploy, actors):
    publisher = actors[0]
    contract = deploy(direct_vm, direct_deploy)
    specs = [
        Spec("alpha", actors[1], "invalid"),
        Spec("bravo", actors[2], "dup0", quote=Q_LOAN),
    ]
    run_to_triage(contract, direct_vm, publisher, specs)
    triage(contract, direct_vm, publisher, 0)
    triage(contract, direct_vm, publisher, 1)
    assert report_of(contract, publisher, 1)["status"] == "revealed"
    assert report_of(contract, publisher, 1)["attempts"] == 0


def test_a_later_report_can_still_be_a_new_root_after_a_duplicate(direct_vm, direct_deploy, actors):
    publisher = actors[0]
    contract = deploy(direct_vm, direct_deploy)
    specs = [
        Spec("alpha", actors[1], "valid_high"),
        Spec("bravo", actors[2], "dup0", quote=Q_LOAN),
        Spec("charlie", actors[3], "valid_low", quote=Q_XREF),
        Spec("delta", actors[4], finding(duplicate_of=2, severity="none"), quote=Q_XREF),
    ]
    run_to_triage(contract, direct_vm, publisher, specs)
    for index in range(4):
        triage(contract, direct_vm, publisher, index)
    assert [report_of(contract, publisher, i)["status"] for i in range(4)] == [
        "valid", "duplicate", "valid", "duplicate"]
    assert report_of(contract, publisher, 3)["duplicate_of"] == 2
    assert report_of(contract, publisher, 3)["severity"] == "low"


# ---------------------------------------------------------------------------- quote anchoring
def test_a_quote_that_is_not_in_the_brief_is_rejected_without_asking_the_model(
    direct_vm, direct_deploy, actors
):
    contract, spec, publisher = _one(direct_vm, direct_deploy, actors, "valid_critical",
                                     quote="Members may keep items over the winter closure.")
    direct_vm.clear_mocks()
    direct_vm.mock_web(BRIEF_URL, {"status": 200, "body": BRIEF})  # and no model mock at all
    triage(contract, direct_vm, publisher, 0)
    report = report_of(contract, publisher, 0)
    assert report["status"] == "rejected"
    assert report["reason"] == "evidence:quote_not_in_brief"
    assert report["review_calls"] == 1 and report["attempts"] == 0


def test_quote_anchoring_is_case_sensitive_and_ignores_only_whitespace(
    direct_vm, direct_deploy, actors
):
    contract, spec, publisher = _one(direct_vm, direct_deploy, actors, "valid_high",
                                     quote="a standard book may be borrowed for 21 days.")
    triage(contract, direct_vm, publisher, 0)
    assert report_of(contract, publisher, 0)["status"] == "rejected"


def test_a_quote_may_span_lines_and_sections_of_the_brief(direct_vm, direct_deploy, actors):
    quote = "1.1 A standard book may be borrowed for 21 days. 1.2 A DVD may be borrowed for 7 days."
    assert quote not in BRIEF_TEXT  # the brief has a line break between the two rules
    contract, spec, publisher = _one(direct_vm, direct_deploy, actors, "valid_high", quote=quote)
    triage(contract, direct_vm, publisher, 0)
    assert report_of(contract, publisher, 0)["status"] == "valid"


def test_a_quote_may_come_from_the_bounty_rules_part_of_the_brief(direct_vm, direct_deploy, actors):
    contract, spec, publisher = _one(direct_vm, direct_deploy, actors, "valid_low",
                                     quote="Out of scope: spelling, grammar, formatting, style")
    triage(contract, direct_vm, publisher, 0)
    assert report_of(contract, publisher, 0)["status"] == "valid"


def test_rejected_reports_stay_rejected_and_the_queue_moves_on(direct_vm, direct_deploy, actors):
    publisher = actors[0]
    contract = deploy(direct_vm, direct_deploy)
    specs = [Spec("alpha", actors[1], "valid_high", quote="A sentence that is nowhere in it."),
             Spec("bravo", actors[2], "valid_low", quote=Q_XREF)]
    run_to_triage(contract, direct_vm, publisher, specs)
    triage(contract, direct_vm, publisher, 0)
    triage(contract, direct_vm, publisher, 1)
    assert [report_of(contract, publisher, i)["status"] for i in range(2)] == ["rejected", "valid"]


# ------------------------------------------------------------------------------ brief faults
@pytest.mark.parametrize(
    "web,reason",
    [
        ({"status": 404, "body": b"not found"}, "brief_source_unavailable"),
        ({"status": 500, "body": b"oops"}, "brief_source_unavailable"),
        ({"status": 429, "body": b"slow down"}, "brief_source_unavailable"),
        ({"status": 302, "body": b""}, "brief_source_unavailable"),
        ({"status": 200, "body": b""}, "brief_empty_artifact"),
        ({"status": 200, "body": BRIEF + b" tampered"}, "brief_hash_mismatch"),
        ({"status": 200, "body": b"x" * 12_001}, "brief_artifact_too_large"),
    ],
)
def test_a_faulty_brief_never_spends_the_reporters_budget(
    direct_vm, direct_deploy, actors, web, reason
):
    contract, spec, publisher = _one(direct_vm, direct_deploy, actors, "valid_high")
    direct_vm.mock_web(BRIEF_URL, web)
    triage(contract, direct_vm, publisher, 0)
    report = report_of(contract, publisher, 0)
    assert report["status"] == "revealed"
    assert report["review_calls"] == 0 and report["attempts"] == 0
    assert report["reason"] == reason
    assert report["retry_at"] == REVEAL_BY + RETRY
    with direct_vm.expect_revert("cooldown"):
        triage(contract, direct_vm, publisher, 0)


def test_no_web_mock_at_all_is_a_brief_fault(direct_vm, direct_deploy, actors):
    contract, spec, publisher = _one(direct_vm, direct_deploy, actors, "valid_high")
    direct_vm.clear_mocks()
    direct_vm.mock_llm(PROMPT_HEAD, json.dumps(finding()))
    triage(contract, direct_vm, publisher, 0)
    report = report_of(contract, publisher, 0)
    assert report["review_calls"] == 0 and report["reason"] == "brief_source_unavailable"


def test_invalid_utf8_brief_is_a_brief_fault(direct_vm, direct_deploy, actors):
    bad = b"\xff\xfe broken brief " + b"x" * 40
    publisher = actors[0]
    contract = deploy(direct_vm, direct_deploy)
    spec = Spec("alpha", actors[1], "valid_high")
    run_to_triage(contract, direct_vm, publisher, [spec], brief_hash=sha256_hex(bad),
                  brief_bytes=len(bad))
    direct_vm.mock_web(BRIEF_URL, {"status": 200, "body": bad})
    triage(contract, direct_vm, publisher, 0)
    assert report_of(contract, publisher, 0)["reason"] == "brief_invalid_utf8"


def test_whitespace_only_brief_is_a_brief_fault(direct_vm, direct_deploy, actors):
    blank = b" \n\t \n  " * 5
    publisher = actors[0]
    contract = deploy(direct_vm, direct_deploy)
    spec = Spec("alpha", actors[1], "valid_high")
    run_to_triage(contract, direct_vm, publisher, [spec], brief_hash=sha256_hex(blank),
                  brief_bytes=len(blank))
    direct_vm.mock_web(BRIEF_URL, {"status": 200, "body": blank})
    triage(contract, direct_vm, publisher, 0)
    assert report_of(contract, publisher, 0)["reason"] == "brief_empty_artifact"


def test_brief_faults_never_exhaust_a_report_and_recovery_works(direct_vm, direct_deploy, actors):
    contract, spec, publisher = _one(direct_vm, direct_deploy, actors, "valid_high")
    now = REVEAL_BY
    direct_vm.mock_web(BRIEF_URL, {"status": 503, "body": b""})
    for _ in range(12):
        triage(contract, direct_vm, publisher, 0)
        now += RETRY
        direct_vm.warp(at(now))
    report = report_of(contract, publisher, 0)
    assert report["status"] == "revealed" and report["review_calls"] == 0
    direct_vm.mock_web(BRIEF_URL, {"status": 200, "body": BRIEF})
    triage(contract, direct_vm, publisher, 0)
    assert report_of(contract, publisher, 0)["status"] == "valid"


def test_a_brief_fault_blocks_the_queue_until_the_review_deadline_then_refunds(
    direct_vm, direct_deploy, actors
):
    publisher = actors[0]
    contract = deploy(direct_vm, direct_deploy)
    specs = [Spec("alpha", actors[1], "valid_high"),
             Spec("bravo", actors[2], "valid_low", quote=Q_XREF)]
    run_to_triage(contract, direct_vm, publisher, specs)
    direct_vm.mock_web(BRIEF_URL, {"status": 404, "body": b""})
    triage(contract, direct_vm, publisher, 0)
    with direct_vm.expect_revert("sealing order"):
        triage(contract, direct_vm, publisher, 1)
    with direct_vm.expect_revert("Triage is still in progress"):
        finalize(contract, direct_vm, actors[9], publisher)
    direct_vm.warp(at(REVIEW_BY))
    finalize(contract, direct_vm, actors[9], publisher)
    for index in range(2):
        report = report_of(contract, publisher, index)
        assert report["status"] == "unscreened"
        assert report["outcome"] == "unscreened_bond_refunded"
    assert credit(contract, actors[1]) == BOND and credit(contract, actors[2]) == BOND
    assert credit(contract, publisher) == bounty_of(contract, publisher)["pool_wei"]
    check_books(contract, actors[:4], [(publisher, BOUNTY_ID)])


# ----------------------------------------------------------------- cooldown and budgets
def test_charged_failures_back_off_exponentially_and_exhaust_the_report(
    direct_vm, direct_deploy, actors
):
    contract, spec, publisher = _one(direct_vm, direct_deploy, actors, "valid_high")
    direct_vm.clear_mocks()
    direct_vm.mock_web(BRIEF_URL, {"status": 200, "body": BRIEF})
    direct_vm.mock_llm(PROMPT_HEAD, "this is not json at all")
    now = REVEAL_BY
    delays = []
    for call in range(1, 9):
        triage(contract, direct_vm, publisher, 0)
        report = report_of(contract, publisher, 0)
        assert report["review_calls"] == call
        delays.append(report["retry_at"] - now)
        if call < 8:
            assert report["status"] == "revealed"
            with direct_vm.expect_revert("cooldown"):
                triage(contract, direct_vm, publisher, 0)
            now = report["retry_at"]
            direct_vm.warp(at(now))
    assert delays == [60, 120, 240, 480, 960, 1920, 3600, 3600]
    final = report_of(contract, publisher, 0)
    assert final["status"] == "unscreened" and final["reason"] == "malformed_or_unavailable_model_output"
    with direct_vm.expect_revert("No report awaits triage"):
        triage(contract, direct_vm, publisher, 0)


def test_cooldown_ends_exactly_at_retry_at(direct_vm, direct_deploy, actors):
    contract, spec, publisher = _one(direct_vm, direct_deploy, actors, "unclear")
    triage(contract, direct_vm, publisher, 0)
    retry_at = report_of(contract, publisher, 0)["retry_at"]
    direct_vm.warp(at(retry_at - 1))
    with direct_vm.expect_revert("cooldown"):
        triage(contract, direct_vm, publisher, 0)
    direct_vm.warp(at(retry_at))
    triage(contract, direct_vm, publisher, 0)
    assert report_of(contract, publisher, 0)["attempts"] == 2


def test_three_inconclusive_assessments_exhaust_the_report(direct_vm, direct_deploy, actors):
    publisher = actors[0]
    contract = deploy(direct_vm, direct_deploy)
    specs = [Spec("alpha", actors[1], "unclear"),
             Spec("bravo", actors[2], "valid_low", quote=Q_XREF)]
    run_to_triage(contract, direct_vm, publisher, specs)
    now = REVEAL_BY
    for attempt in range(1, 4):
        triage(contract, direct_vm, publisher, 0)
        report = report_of(contract, publisher, 0)
        assert report["attempts"] == attempt
        now = report["retry_at"]
        direct_vm.warp(at(now))
    report = report_of(contract, publisher, 0)
    assert report["status"] == "unscreened" and report["reason"] == "triage_budget_exhausted"
    # An exhausted report no longer blocks the queue.
    triage(contract, direct_vm, publisher, 1)
    assert report_of(contract, publisher, 1)["status"] == "valid"


def test_an_inconclusive_report_can_still_become_decisive_on_a_later_try(
    direct_vm, direct_deploy, actors
):
    contract, spec, publisher = _one(direct_vm, direct_deploy, actors, "unclear")
    triage(contract, direct_vm, publisher, 0)
    retry_at = report_of(contract, publisher, 0)["retry_at"]
    spec.verdict = "valid_medium"
    direct_vm.clear_mocks()
    serve(direct_vm, [spec])
    direct_vm.warp(at(retry_at))
    triage(contract, direct_vm, publisher, 0)
    report = report_of(contract, publisher, 0)
    assert (report["status"], report["severity"], report["attempts"], report["review_calls"]) == (
        "valid", "medium", 2, 2)


def test_a_decisive_verdict_is_final(direct_vm, direct_deploy, actors):
    contract, spec, publisher = _one(direct_vm, direct_deploy, actors, "invalid")
    triage(contract, direct_vm, publisher, 0)
    spec.verdict = "valid_critical"
    direct_vm.clear_mocks()
    serve(direct_vm, [spec])
    direct_vm.warp(at(REVEAL_BY + 7200))
    with direct_vm.expect_revert("No report awaits triage"):
        triage(contract, direct_vm, publisher, 0)
    assert report_of(contract, publisher, 0)["status"] == "invalid"


# ------------------------------------------------------------------------------- mirror
def test_mirroring_the_brief_removes_the_web_dependency(direct_vm, direct_deploy, actors):
    contract, spec, publisher = _one(direct_vm, direct_deploy, actors, "valid_high")
    direct_vm.sender = actors[7]  # anyone may mirror
    contract.mirror_brief(addr(publisher), BOUNTY_ID, BRIEF_TEXT)
    assert bounty_of(contract, publisher)["brief_mirrored"] is True
    assert contract.get_brief_mirror(addr(publisher), BOUNTY_ID) == BRIEF_TEXT
    direct_vm.mock_web(BRIEF_URL, {"status": 404, "body": b"gone"})
    triage(contract, direct_vm, publisher, 0)
    assert report_of(contract, publisher, 0)["status"] == "valid"


def test_a_tampered_web_copy_is_ignored_once_the_brief_is_mirrored(direct_vm, direct_deploy, actors):
    contract, spec, publisher = _one(direct_vm, direct_deploy, actors, "valid_high")
    contract.mirror_brief(addr(publisher), BOUNTY_ID, BRIEF_TEXT)
    direct_vm.mock_web(BRIEF_URL, {"status": 200, "body": b"a different document entirely"})
    triage(contract, direct_vm, publisher, 0)
    assert report_of(contract, publisher, 0)["status"] == "valid"


def test_mirror_unblocks_a_stalled_triage(direct_vm, direct_deploy, actors):
    contract, spec, publisher = _one(direct_vm, direct_deploy, actors, "valid_high")
    direct_vm.mock_web(BRIEF_URL, {"status": 404, "body": b""})
    triage(contract, direct_vm, publisher, 0)
    assert report_of(contract, publisher, 0)["reason"] == "brief_source_unavailable"
    direct_vm.warp(at(REVEAL_BY + RETRY))
    contract.mirror_brief(addr(publisher), BOUNTY_ID, BRIEF_TEXT)
    triage(contract, direct_vm, publisher, 0)
    assert report_of(contract, publisher, 0)["status"] == "valid"


@pytest.mark.parametrize(
    "text",
    [
        BRIEF_TEXT + " ",
        BRIEF_TEXT.replace("21 days", "22 days"),
        BRIEF_TEXT.replace("\n", "\r\n"),
        "",
        "short",
    ],
)
def test_a_mirror_that_is_not_the_committed_brief_is_refused(
    direct_vm, direct_deploy, actors, text
):
    contract, spec, publisher = _one(direct_vm, direct_deploy, actors, "valid_high")
    with direct_vm.expect_revert("Mirror does not match the committed brief"):
        contract.mirror_brief(addr(publisher), BOUNTY_ID, text)
    assert bounty_of(contract, publisher)["brief_mirrored"] is False
    assert contract.get_brief_mirror(addr(publisher), BOUNTY_ID) == ""


def test_a_brief_can_be_mirrored_only_once(direct_vm, direct_deploy, actors):
    contract, spec, publisher = _one(direct_vm, direct_deploy, actors, "valid_high")
    contract.mirror_brief(addr(publisher), BOUNTY_ID, BRIEF_TEXT)
    with direct_vm.expect_revert("Brief is already mirrored"):
        contract.mirror_brief(addr(publisher), BOUNTY_ID, BRIEF_TEXT)


def test_mirror_of_an_unknown_bounty_and_after_finalization_is_refused(
    direct_vm, direct_deploy, actors
):
    contract, spec, publisher = _one(direct_vm, direct_deploy, actors, "valid_high")
    with direct_vm.expect_revert("Bounty not found"):
        contract.mirror_brief(addr(publisher), "nope", BRIEF_TEXT)
    triage(contract, direct_vm, publisher, 0)
    finalize(contract, direct_vm, actors[9], publisher)
    with direct_vm.expect_revert("Bounty is not open"):
        contract.mirror_brief(addr(publisher), BOUNTY_ID, BRIEF_TEXT)


def test_the_declared_brief_size_must_match_for_a_mirror_to_be_accepted(
    direct_vm, direct_deploy, actors
):
    """A bounty that declares a wrong size can never be mirrored, so the size is not decorative."""
    publisher = actors[0]
    contract = deploy(direct_vm, direct_deploy)
    spec = Spec("alpha", actors[1], "valid_high")
    run_to_triage(contract, direct_vm, publisher, [spec], brief_bytes=len(BRIEF) + 1)
    with direct_vm.expect_revert("Mirror does not match the committed brief"):
        contract.mirror_brief(addr(publisher), BOUNTY_ID, BRIEF_TEXT)
