"""A failed check is only a possible bug; a confirmed one needs proof or a person."""
from types import SimpleNamespace

import pytest

from app.automation.telemetry import evaluate_js_error_impact
from app.services.bug_evidence import confirmation_of, proof_of_bug

PAGE = "https://shop.test/staff"


def _result(snapshot=None, **more):
    defaults = {"status": "failed", "error_description": "Expected text 'Ada' not found", "console_errors": [], "network_errors": []}
    return SimpleNamespace(response_snapshot={"page_url": PAGE, **(snapshot or {})}, **{**defaults, **more})


def _bug(result, status="open", module="frontend"):
    return SimpleNamespace(status=status, module_type=module, test_result=result)


ABORTED = {"url": "https://shop.test/livewire/update", "attribution": "FIRST_PARTY", "source": "first_party",
           "relevance": "relevant_http_error", "failure": "net::ERR_ABORTED"}


def test_a_failed_check_alone_is_not_confirmed():
    """The real case: the test left the page before Save was answered and then did not find the new name."""
    result = _result({"captured_responses": [{"url": PAGE, "status": 200}]}, network_errors=[ABORTED])
    assert confirmation_of(_bug(result)) is None
    impact = evaluate_js_error_impact([], [ABORTED], steps_succeeded=False, has_functional_failure=True)
    assert (impact["classification"], impact["confidence"]) == ("POTENTIAL_BUG", "low")
    assert impact["has_failed_api_correlation"] is False


def test_a_person_can_confirm_it():
    assert confirmation_of(_bug(_result(), status="acknowledged")) == "Confirmed by a person."


SAVED = [{"action": "click", "status": "passed", "page_messages": ["Settings saved successfully."]},
         {"action": "assert_value", "status": "failed"}]


@pytest.mark.parametrize(
    "result,words",
    [
        (_result({"captured_responses": [{"url": "https://shop.test/save", "status": 500}]}), "server"),
        (_result(console_errors=[{"source": "first_party", "relevance": "blocking_app_error", "is_pageerror": True,
                                  "message": "TypeError: x is undefined"}]), "script"),
        (_result(network_errors=[{"url": "/api/login", "status": 500}]), "server"),
        (_result({"failed_action": "check_responsive"}), "wider"),
        (_result({"step_results": SAVED}), "saved"),
    ],
)
def test_proof_of_the_websites_own_fault_confirms_it(result, words):
    assert words in proof_of_bug(result)


@pytest.mark.parametrize(
    "result",
    [
        _result({"captured_responses": [{"url": "https://ads.test/x", "status": 500}]}),  # somebody else's server
        _result({"captured_responses": [{"url": PAGE, "status": 422}]}),  # refused input
        _result({"step_results": [{**SAVED[0], "page_messages": ["The name field is required."]}, SAVED[1]]}),
        _result({"captured_responses": [{"url": PAGE, "status": 500}]}, status="error"),
    ],
)
def test_other_signs_are_not_proof(result):
    assert proof_of_bug(result) is None
