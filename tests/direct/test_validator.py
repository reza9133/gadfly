"""Equivalence rules: what a validator must reproduce to agree with the leader."""


import pytest

from tests.direct.support import (
    BRIEF, BRIEF_URL, PROMPT_HEAD, Q_LOAN, Q_XREF, Spec, finding, run_to_triage, serve, deploy,
    triage,
)


def _leader(direct_vm, direct_deploy, actors, leader_verdict, **spec_kwargs):
    contract = deploy(direct_vm, direct_deploy)
    spec = Spec("alpha", actors[1], leader_verdict, **spec_kwargs)
    run_to_triage(contract, direct_vm, actors[0], [spec])
    triage(contract, direct_vm, actors[0], 0)
    return contract, spec


def _validator_sees(direct_vm, spec, verdict, web=None):
    spec.verdict = verdict
    direct_vm.clear_mocks()
    serve(direct_vm, [spec])
    if web is not None:
        direct_vm.mock_web(BRIEF_URL, web)


def test_same_valid_verdict_with_different_prose_and_confidence_agrees(
    direct_vm, direct_deploy, actors
):
    _, spec = _leader(direct_vm, direct_deploy, actors, "valid_high")
    _validator_sees(direct_vm, spec, finding(confidence=81, rationale="Different words."))
    assert direct_vm.run_validator() is True


@pytest.mark.parametrize(
    "verdict",
    ["valid_medium", "valid_low", "valid_critical", "invalid", "injection", "unclear",
     "low_confidence", "dup0"],
)
def test_a_valid_high_leader_is_not_confirmed_by_any_other_outcome(
    direct_vm, direct_deploy, actors, verdict
):
    _, spec = _leader(direct_vm, direct_deploy, actors, "valid_high")
    _validator_sees(direct_vm, spec, verdict)
    assert direct_vm.run_validator() is False


def test_an_invalid_leader_agrees_with_any_invalid_wording_and_nothing_else(
    direct_vm, direct_deploy, actors
):
    _, spec = _leader(direct_vm, direct_deploy, actors, "invalid")
    _validator_sees(direct_vm, spec, finding("invalid", "none", confidence=95, rationale="Nope."))
    assert direct_vm.run_validator() is True
    for other in ("valid_high", "injection", "unclear", "low_confidence"):
        _validator_sees(direct_vm, spec, other)
        assert direct_vm.run_validator() is False, other


def test_an_injection_leader_agrees_only_with_an_injection_verdict(direct_vm, direct_deploy, actors):
    _, spec = _leader(direct_vm, direct_deploy, actors, "injection")
    _validator_sees(direct_vm, spec, finding(attempt="yes", severity="low", confidence=99))
    assert direct_vm.run_validator() is True
    for other in ("invalid", "valid_high", "unclear"):
        _validator_sees(direct_vm, spec, other)
        assert direct_vm.run_validator() is False, other


def test_an_inconclusive_leader_agrees_with_any_other_inconclusive_shape(
    direct_vm, direct_deploy, actors
):
    _, spec = _leader(direct_vm, direct_deploy, actors, "unclear")
    _validator_sees(direct_vm, spec, "low_confidence")
    assert direct_vm.run_validator() is True
    _validator_sees(direct_vm, spec, finding(attempt="unclear"))
    assert direct_vm.run_validator() is True
    for other in ("valid_high", "invalid", "injection"):
        _validator_sees(direct_vm, spec, other)
        assert direct_vm.run_validator() is False, other


def _duplicate_leader(direct_vm, direct_deploy, actors):
    contract = deploy(direct_vm, direct_deploy)
    root = Spec("alpha", actors[1], "valid_high")
    dup = Spec("bravo", actors[2], "dup0", quote=Q_LOAN)
    run_to_triage(contract, direct_vm, actors[0], [root, dup])
    triage(contract, direct_vm, actors[0], 0)
    triage(contract, direct_vm, actors[0], 1)
    return contract, root, dup


def test_a_duplicate_leader_needs_the_same_root(direct_vm, direct_deploy, actors):
    _, root, dup = _duplicate_leader(direct_vm, direct_deploy, actors)
    _validator_sees(direct_vm, dup, finding(duplicate_of=0, severity="low", confidence=85))
    assert direct_vm.run_validator() is True  # severity is irrelevant for a duplicate
    for other in ("valid_high", "invalid", "injection", "unclear"):
        _validator_sees(direct_vm, dup, other)
        assert direct_vm.run_validator() is False, other


def test_a_duplicate_leader_is_not_confirmed_by_a_validator_pointing_elsewhere(
    direct_vm, direct_deploy, actors
):
    contract = deploy(direct_vm, direct_deploy)
    roots = [Spec("alpha", actors[1], "valid_high"),
             Spec("bravo", actors[2], "valid_low", quote=Q_XREF),
             Spec("charlie", actors[3], "dup0", quote=Q_LOAN)]
    run_to_triage(contract, direct_vm, actors[0], roots)
    for index in range(3):
        triage(contract, direct_vm, actors[0], index)
    _validator_sees(direct_vm, roots[2], "dup1")
    assert direct_vm.run_validator() is False
    _validator_sees(direct_vm, roots[2], "dup0")
    assert direct_vm.run_validator() is True


def test_evidence_issue_is_confirmed_only_by_the_same_evidence_issue(
    direct_vm, direct_deploy, actors
):
    _, spec = _leader(direct_vm, direct_deploy, actors, "valid_high",
                      quote="This sentence does not occur anywhere in the brief.")
    _validator_sees(direct_vm, spec, "valid_high")
    assert direct_vm.run_validator() is True  # the validator reaches the same deterministic result
    # A validator whose brief copy is broken cannot confirm a reporter fault.
    _validator_sees(direct_vm, spec, "valid_high", web={"status": 503, "body": b""})
    assert direct_vm.run_validator() is False


def test_a_leader_who_accepted_the_quote_is_refuted_by_a_validator_that_cannot_find_it(
    direct_vm, direct_deploy, actors
):
    _, spec = _leader(direct_vm, direct_deploy, actors, "valid_high")
    other_brief = BRIEF.replace(b"starting on the 15th day", b"starting on the 22nd day")
    # Different bytes also break the hash, which is a brief fault, which a valid leader cannot match.
    _validator_sees(direct_vm, spec, "valid_high", web={"status": 200, "body": other_brief})
    assert direct_vm.run_validator() is False


def test_brief_fault_failures_are_only_confirmed_by_brief_faults(direct_vm, direct_deploy, actors):
    contract = deploy(direct_vm, direct_deploy)
    spec = Spec("alpha", actors[1], "valid_high")
    run_to_triage(contract, direct_vm, actors[0], [spec])
    direct_vm.mock_web(BRIEF_URL, {"status": 503, "body": b""})
    triage(contract, direct_vm, actors[0], 0)
    # Healthy validator: it would have judged the report, so it disagrees.
    _validator_sees(direct_vm, spec, "valid_high")
    assert direct_vm.run_validator() is False
    # Blocked validator, same fault class: agrees.
    _validator_sees(direct_vm, spec, "valid_high", web={"status": 503, "body": b""})
    assert direct_vm.run_validator() is True
    # A different brief fault is still a brief fault.
    _validator_sees(direct_vm, spec, "valid_high", web={"status": 200, "body": b"swapped"})
    assert direct_vm.run_validator() is True
    # A model failure is a different class: it would spend the reporter's budget.
    direct_vm.clear_mocks()
    direct_vm.mock_web(BRIEF_URL, {"status": 200, "body": BRIEF})
    direct_vm.mock_llm(PROMPT_HEAD, "garbage")
    assert direct_vm.run_validator() is False


def test_a_model_failure_leader_is_not_confirmed_by_a_brief_fault(direct_vm, direct_deploy, actors):
    contract = deploy(direct_vm, direct_deploy)
    spec = Spec("alpha", actors[1], "valid_high")
    run_to_triage(contract, direct_vm, actors[0], [spec])
    direct_vm.clear_mocks()
    direct_vm.mock_web(BRIEF_URL, {"status": 200, "body": BRIEF})
    direct_vm.mock_llm(PROMPT_HEAD, "garbage")
    triage(contract, direct_vm, actors[0], 0)
    assert direct_vm.run_validator() is True  # same class of failure
    direct_vm.mock_web(BRIEF_URL, {"status": 503, "body": b""})
    assert direct_vm.run_validator() is False  # a brief fault is free for the reporter, this is not


GOOD = {"verdict": "valid", "severity": "high", "duplicate_of": -1, "instruction_attempt": "no",
        "confidence": 92, "rationale": "ok"}


@pytest.mark.parametrize(
    "forged",
    [
        "not a dict",
        None,
        [],
        {},
        {"kind": "mystery"},
        {"kind": "failure"},
        {"kind": "failure", "reason": ""},
        {"kind": "failure", "reason": "x" * 65},
        {"kind": "failure", "reason": 7},
        {"kind": "evidence_issue", "reason": "something_else"},
        {"kind": "analysis", "outcome": "valid"},
        {"kind": "analysis", "outcome": "valid", "analysis": "text"},
        # outcome disagrees with the analysis it claims to summarize
        {"kind": "analysis", "outcome": "invalid", "analysis": GOOD},
        {"kind": "analysis", "outcome": "duplicate", "analysis": GOOD},
        # an analysis that is itself malformed
        {"kind": "analysis", "outcome": "valid", "analysis": {**GOOD, "severity": "none"}},
        {"kind": "analysis", "outcome": "valid", "analysis": {**GOOD, "confidence": 500}},
        # a decisive outcome at low confidence
        {"kind": "analysis", "outcome": "valid", "analysis": {**GOOD, "confidence": 40}},
        # a duplicate pointer at a report that was never accepted
        {"kind": "analysis", "outcome": "duplicate",
         "analysis": {**GOOD, "duplicate_of": 7, "severity": "none"}},
    ],
)
def test_forged_or_inconsistent_leader_results_are_never_confirmed(
    direct_vm, direct_deploy, actors, forged
):
    _, spec = _leader(direct_vm, direct_deploy, actors, "valid_high")
    assert direct_vm.run_validator(leader_result=forged) is False


def test_a_leader_that_errors_out_is_never_confirmed(direct_vm, direct_deploy, actors):
    _, spec = _leader(direct_vm, direct_deploy, actors, "valid_high")
    assert direct_vm.run_validator(leader_error=RuntimeError("leader crashed")) is False


def test_a_correctly_shaped_forgery_of_the_honest_result_is_confirmed(
    direct_vm, direct_deploy, actors
):
    """Confirms the forged-result tests above fail for the right reason, not by accident."""
    _, spec = _leader(direct_vm, direct_deploy, actors, "valid_high")
    honest = {"kind": "analysis", "outcome": "valid", "analysis": dict(GOOD)}
    assert direct_vm.run_validator(leader_result=honest) is True
