import hashlib

import pytest


EXTRA_ACCOUNT_BALANCE = 10**21  # 1000 GEN: far more than any test deposits plus v0.6 tx fees


@pytest.fixture
def actors(direct_accounts, direct_vm):
    """Ten framework accounts plus twelve funded deterministic extras for capacity tests.

    genlayer-test 0.30.0 charges transaction fees against the sender's native balance, and only
    the ten framework accounts start funded. The ``gadfly-extra-*`` accounts are therefore
    funded here, otherwise a test that needs more than ten actors (for example the sixteen
    reporters of ``test_sixteen_reports_fill_a_maximum_bounty``) fails on fees, not on contract logic.
    """
    extra = [hashlib.sha256(f"gadfly-extra-{i}".encode()).digest()[:20] for i in range(12)]
    for account in extra:
        direct_vm.deal(account, EXTRA_ACCOUNT_BALANCE)
    return list(direct_accounts) + extra


@pytest.fixture(autouse=True)
def _llm_answers_arrive_as_text(monkeypatch):
    """Deliver mocked LLM answers as text, exactly as GenVM v0.4 does on the network.

    With ``response_format="json"`` the v0.4 SDK receives the model answer as a JSON *string*
    and parses it itself. genlayer-test 0.30.0 pre-parses a JSON mock into a dict, which the
    SDK rejects ("JSON result is not text"), so every screening would fail with a malformed
    model output. Returning the mock unchanged keeps the contract's real decode path under test.
    """
    from gltest.direct import wasi_mock

    def handle(vm, data):
        prompt = data.get("prompt", "")
        response = vm._match_llm_mock(prompt)
        if response is not None:
            return {"ok": response}
        return original(vm, data)

    original = wasi_mock._handle_llm_request
    monkeypatch.setattr(wasi_mock, "_handle_llm_request", handle)
    yield


@pytest.fixture(autouse=True)
def _latest_web_mock_wins(direct_vm):
    """Make a later ``mock_web`` for the same URL replace the earlier one.

    genlayer-test appends mocks and answers with the first match, so a test that serves a
    healthy page in its setup and then re-mocks the same URL with a failure would keep
    receiving the healthy page. Replacing in place keeps hit-tracking indices stable.
    """
    original = direct_vm.mock_web

    def mock_web(url_pattern, response):
        for index, (pattern, _old) in enumerate(direct_vm._web_mocks):
            if pattern.pattern == url_pattern and _old.get("method", "GET") == response.get("method", "GET"):
                direct_vm._web_mocks[index] = (pattern, response)
                return
        original(url_pattern, response)

    direct_vm.mock_web = mock_web
    yield
