"""Translation of saved browser scenarios to executor steps (in memory: no database, no browser)."""

import re
import time

import pytest

from app.automation.browser_scenario import BrowserScenarioError, compile_browser_scenario, route_matches
from app.automation.frontend_executor import FRONTEND_ACTION_REGISTRY
from app.automation.playwright_services import ErrorClassifier
from app.testing_library import ExpectedResult, FunctionalTestCase, TestStep
from app.testing_library.persistence_bridge import redact_functional_case_fields

BASE = "http://site.test/app"
VISIBLE = {"action": "assert_visible", "selector": "h1"}


def compiled(steps, *, secrets=(), **definition):
    return compile_browser_scenario({"steps": steps, **definition}, base_url=BASE, available_secrets=secrets)


def functional(*steps, expected=None, **fields) -> FunctionalTestCase:
    return FunctionalTestCase(
        test_case_id="FE-1", module="core", feature="forms", title="Scenario", description="A scenario",
        steps=[
            TestStep(step_number=i, scope="frontend", description="Run step", expected_outcome="Works", **s)
            for i, s in enumerate(steps, start=1)
        ],
        expected_results=[ExpectedResult(summary="Works", **(expected or {"assertions": [VISIBLE]}))],
        **fields,
    )


def test_functional_steps_are_saved_in_the_canonical_format_without_losing_fields():
    case = functional(
        {"action": "navigate", "target": "/login"},
        {"action": "Fill", "target": "#user", "input_data": {"value": "qa"}, "assertions": [VISIBLE]},
    )
    saved = case.to_structured_definition()
    navigate, fill = saved["steps"]
    assert navigate["url"] == navigate["target"] == "/login" and "selector" not in navigate
    assert (fill["action"], fill["selector"], fill["value"]) == ("fill", "#user", "qa")
    assert fill["input_data"] == {"value": "qa"} and fill["assertions"] == [VISIBLE]
    assert FunctionalTestCase.from_structured_definition(saved) == case

    steps = compile_browser_scenario(saved, base_url=BASE).steps
    assert [(s.source, s.action, s.target) for s in steps] == [
        ("step 1", "navigate", "/login"),
        ("step 2", "fill", "#user"),
        ("step 2 assertion 1", "assert_visible", "h1"),
        ("expected result 1 assertion 1", "assert_visible", "h1"),
    ]
    assert all(s.action in FRONTEND_ACTION_REGISTRY for s in steps)


def test_lone_input_is_the_field_value_and_mixed_input_is_rejected():
    def fill(data):
        steps = [{"action": "navigate", "target": "/a"}, {"action": "fill", "target": "#name", "input_data": data}]
        return compile_browser_scenario(functional(*steps).to_structured_definition(), base_url=BASE).steps[1].params

    assert fill({"name": "Ada"})["value"] == fill({"full_name": "Ada"})["value"] == "Ada"
    assert "name" not in fill({"name": "Ada"})
    for ambiguous in ({"email": "a", "name": "b"}, {"email": "a", "phone": "b"}):
        with pytest.raises(BrowserScenarioError, match="email"):
            fill(ambiguous)


def test_reviewer_edits_to_steps_are_what_runs():
    saved = functional({"action": "navigate", "target": "/old"}).to_structured_definition()
    saved["steps"] = [{"action": "navigate", "url": "/new"}]
    assert compile_browser_scenario(saved, base_url=BASE).steps[0].target == "/new"

    saved["steps"] = [{"action": "navigate", "url": "/new", "target": "/old"}]
    with pytest.raises(BrowserScenarioError, match="conflicting"):
        compile_browser_scenario(saved, base_url=BASE)


def test_generated_steps_are_unchanged():
    steps = [
        {"action": "fill", "label": "Email", "value": "qa@example.test"},
        {"action": "click", "role": "button", "name": "Send"},
        {"action": "assert_url", "expected_pattern": "/done"},
    ]
    scenario = compiled(steps, start_url="/contact")
    assert scenario.start_url == "/contact"
    assert [{k: v for k, v in s.params.items() if k != "allow_self_heal"} for s in scenario.steps] == steps
    assert "allow_self_heal" not in scenario.steps[1].params  # documented healing of actions is kept
    assert scenario.steps[2].params["allow_self_heal"] is False

    # navigate without a url means the page the generated case declares
    assert compiled([{"action": "navigate"}, VISIBLE], start_url="/contact").steps[0].target == "/contact"


@pytest.mark.parametrize(
    ("steps", "message"),
    [
        ([], "no steps"),
        (["click"], "not a step"),
        ([{"selector": "#a"}], "no action"),
        ([{"action": "navigate"}], "no route"),
        ([{"action": "navigate", "url": "javascript:alert(1)"}], "not name a route"),
        ([{"action": "api_request", "target": "/x"}], "Unsupported action 'api_request'"),
        ([{"action": "assert_route", "target": "/x"}], "Unsupported action 'assert_route'"),
        ([{"action": "click", "selector": "#a", "slector": "#b"}], "slector"),
        ([{"action": "click", "target": "#a", "selector": "#b"}], "conflicting"),
        ([{"action": "click", "target": "/login"}], "route where a selector is needed"),
        ([{"action": "click", "selector": "#a", "input_data": {"speed": "slow"}}], "speed"),
        ([{"action": "fill", "selector": "#a", "value": "[REDACTED]"}], "redacted"),
        ([{"action": "fill", "selector": "#a", "value": "vault:qa.password"}], "vault:"),
        ([{"action": "assert_title"}], "expected text"),
        ([{"action": "assert_url"}], "expected URL"),
        ([{"action": "assert_attribute", "selector": "#a", "attribute": "type"}], "expected value"),
    ],
)
def test_untranslatable_steps_are_rejected_as_definition_errors(steps, message):
    with pytest.raises(BrowserScenarioError, match=message) as exc:
        compiled(steps, start_url="/x" if "no route" not in message else None)
    assert ErrorClassifier.classify(exc.value).code == "test_definition_error"


def test_missing_start_page_is_rejected():
    with pytest.raises(BrowserScenarioError, match="no route"):
        compiled([VISIBLE])
    saved = functional({"action": "click", "target": "#go"}).to_structured_definition()
    with pytest.raises(BrowserScenarioError, match="no route"):
        compile_browser_scenario({**saved, "start_url": f"{BASE}/"}, base_url=BASE)  # only the plan's target
    assert compile_browser_scenario({**saved, "start_url": "/cart"}, base_url=BASE).start_url == "/cart"


def test_secret_references_survive_saving_and_raw_values_do_not():
    case = functional(
        {"action": "navigate", "target": "/login"},
        {"action": "fill", "target": "#password", "input_data": {"password": "{{AUTH_PASSWORD}}"}},
        {"action": "fill", "target": "#pin",
         "secret_refs": [{"secret_ref": "{{AUTH_PASSWORD}}", "purpose": "login"}]},
    )
    saved = redact_functional_case_fields(case).to_structured_definition()
    with pytest.raises(BrowserScenarioError, match="AUTH_PASSWORD"):
        compile_browser_scenario(saved, base_url=BASE)
    steps = compile_browser_scenario(saved, base_url=BASE, available_secrets={"{{AUTH_PASSWORD}}": "x"}).steps
    assert [s.params.get("value") for s in steps[1:3]] == ["{{AUTH_PASSWORD}}"] * 2

    raw = case.model_copy(
        update={"steps": [case.steps[1].model_copy(update={"input_data": {"password": "hunter2"}})]}
    )
    assert "hunter2" not in str(redact_functional_case_fields(raw).to_structured_definition())


def test_required_authentication_profile_is_enforced():
    saved = functional(
        {"action": "navigate", "target": "/account"},
        dependencies=[{"dependency_type": "auth_profile", "target_id": "member"}],
    ).to_structured_definition()
    with pytest.raises(BrowserScenarioError, match="member"):
        compile_browser_scenario(saved, base_url=BASE)
    assert compile_browser_scenario(saved, base_url=BASE, authenticated=True).verifies


@pytest.mark.parametrize(
    ("assertion", "action"),
    [
        ({"type": "visible", "target": "#a"}, "assert_visible"),
        ({"type": "url", "value": "/done"}, "assert_url"),
        ({"action": "wait_for_text", "expected_text": "Done"}, "wait_for_text"),
    ],
)
def test_assertion_spellings(assertion, action):
    saved = functional({"action": "navigate", "target": "/a"}, expected={"assertions": [assertion]})
    scenario = compile_browser_scenario(saved.to_structured_definition(), base_url=BASE)
    assert scenario.steps[-1].action == action and scenario.verifies


def test_actions_alone_verify_nothing():
    assert not compiled([{"action": "navigate", "url": "/a"}, {"action": "click", "selector": "#b"}]).verifies


@pytest.mark.parametrize(
    ("expected", "url", "matches"),
    [
        ("/login", "http://site.test/app/login", True),
        ("/app/login", "http://site.test/app/login/", True),
        ("/login", "http://site.test/app/login?error=1", True),
        ("/login", "http://site.test/app/?next=/login", False),
        ("/login", "http://site.test/app/login-help", False),
        ("/", "http://site.test/app/", True),
        ("/", "http://site.test/app/login", False),
        ("/items?page=2", "http://site.test/app/items?page=1", False),
        ("**/orders/*", "http://site.test/app/orders/7", True),
        ("dashboard", "http://site.test/app/user/dashboard", True),
    ],
)
def test_route_matches(expected, url, matches):
    assert route_matches(BASE, expected, url) is matches


def test_unique_values_are_the_same_within_a_run_and_new_in_the_next() -> None:
    definition = {
        "steps": [
            {"action": "navigate", "url": "/staff/create"},
            {"action": "fill", "selector": "#name", "value": "QA {{UNIQUE}}"},
            {"action": "assert_text", "selector": "body", "expected_text": "QA {{UNIQUE}}"},
        ]
    }
    first = compile_browser_scenario(definition, base_url=BASE).steps
    time.sleep(0.005)
    second = compile_browser_scenario(definition, base_url=BASE).steps
    assert re.fullmatch(r"QA \d{9}", first[1].params["value"])
    assert first[1].params["value"] == first[2].params["expected_text"] != second[1].params["value"]
    assert "{{UNIQUE}}" in definition["steps"][1]["value"], "the approved definition stays as it is"
