"""Scripts are read, never executed, and say exactly what the steps say."""

from typing import get_args

import pytest

from app.automation.browser_scenario import BrowserScenarioError, compile_browser_scenario
from app.automation.playwright_script import ScriptError, plain_steps, read_script, script_for, write_script
from app.models.discovery import DiscoveredPage
from app.schemas.test_generation import ALLOWED_FRONTEND_ACTIONS, FrontendActionStep
from app.services.test_validator import TestValidationError, validate_frontend_generation

AI_SCRIPT = '''
import re
from playwright.sync_api import Page, expect

def test_add_staff(page: Page) -> None:
    """A new staff member shows in the list"""
    name = f"QA Staff {UNIQUE}"
    page.goto(f"{BASE_URL}/staff/new", wait_until="networkidle")
    page.wait_for_load_state("networkidle")
    save = page.get_by_role("button", name="Save")
    page.locator("#name").describe("Name field").fill(name)
    page.locator("#role").select_option(label="Agent")
    page.fill("#email", "qa" + UNIQUE + "@example.com")
    save.first.click(timeout=5000)
    toggle(page.locator("#active"))
    expect(page).to_have_url(re.compile(re.escape("/staff")))
    expect(page.locator("body")).to_contain_text(name)
'''


def _short(steps):
    return [{k: v for k, v in s.items() if v != []} for s in steps]


def test_the_ai_script_becomes_steps():
    assert _short(read_script(AI_SCRIPT)) == [
        {"action": "navigate", "url": "/staff/new"},
        {"action": "fill", "selector": "#name", "target_description": "Name field", "value": "QA Staff {{UNIQUE}}"},
        {"action": "select", "selector": "#role", "value": "Agent"},
        {"action": "fill", "selector": "#email", "value": "qa{{UNIQUE}}@example.com"},
        {"action": "click", "role": "button", "accessible_name": "Save", "timeout_ms": 5000},
        {"action": "toggle", "selector": "#active"},
        {"action": "assert_url", "url": "/staff"},
        {"action": "assert_text", "selector": "body", "expected_text": "QA Staff {{UNIQUE}}"},
    ]


@pytest.mark.parametrize(
    "line",
    [
        "import os",
        "from subprocess import run",
        "import re as page",
        "open('.env').read()",
        "__import__('os').system('dir')",
        "page.evaluate('fetch(1)')",
        "page.context.cookies()",
        "page.route('**', None)",
        "page.locator('#a').evaluate('x')",
        "for i in range(9):\n    page.click('#a')",
        "while True: pass",
        "if True:\n    page.click('#a')",
        "with open('x') as f: pass",
        "x = lambda: 1",
        "x = [i for i in (1, 2)]",
        "x = ().__class__.__bases__",
        "x = page.__class__",
        "x = f'{page.url!r}'",
        "x = 'a' * 10**9",
        "PASSWORD = 'known'",
        "page.click('#a', **{'force': True})",
        "page.click('#a', force=True)",
        "step('run_code', value='x')",
        "step('click', selector='#a', nonsense=1)",
        "print(PASSWORD)",
        "del page",
        "assert True",
        "page.click('#a'); exec('1')",
        "def helper(): pass",
        "@decorated\ndef test_x(page): page.click('#a')",
        "def test_x(page, x=open('f')): page.click('#a')",
        "expect(page).to_have_url(re.compile('.*'))",
        "page.click('#a'",
    ],
)
def test_anything_else_is_refused(line, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ScriptError):
        read_script(f"page.goto('/')\n{line}")


def test_a_huge_or_deep_script_is_refused():
    for script in ("#" * 30_000, "x = " + "(" * 5_000 + "1" + ")" * 5_000, "x = " + "'a'+" * 4_000 + "'a'"):
        with pytest.raises(ScriptError):
            read_script(script)


FULL = {
    "selector": "#a", "accessible_name": "It's \"x\" {y}", "alternative_selectors": ["[name='a']", "text=ü\n"],
    "target_description": "The field", "value": "{{UNIQUE}}{a}", "url": "/x?y=1", "expected_text": "{{AUTH_USERNAME}}",
    "expected_count": 0, "expected_status": 200, "timeout_ms": 700, "viewport_width": 375, "viewport_height": 667, "scroll_y": 5,
}


@pytest.mark.parametrize("action", get_args(ALLOWED_FRONTEND_ACTIONS))
@pytest.mark.parametrize(
    "fields",
    [
        {}, {"selector": "#a"}, FULL,
        {"selector": "#a", "value": "x", "expected_text": "y", "url": "https://x.test/", "attribute": "href"},
        {"role": "button", "accessible_name": "Save"}, {"label": "Name", "value": "{{AUTH_PASSWORD}}"},
        {"frame_selector": "#f", "selector": "#a"}, {"xpath": "//a", "text": "b"}, {"name": "n", "test_id": "t"},
        {"selector": "", "value": ""},
    ],
)
def test_every_step_survives_the_way_there_and_back(action, fields):
    steps = [{"action": action, **fields}]
    script = write_script("[FE-001] A \"title\"", steps)
    assert script is not None
    assert read_script(script) == plain_steps(steps) == [FrontendActionStep(**steps[0]).model_dump(exclude_none=True)]


def test_usual_steps_look_like_playwright():
    script = write_script("Log in", [
        {"action": "navigate", "url": "/login"},
        {"action": "fill", "selector": "#pw", "value": "{{AUTH_PASSWORD}}", "target_description": "Password field"},
        {"action": "assert_visible", "selector": "#menu"},
    ])
    assert 'page.goto(BASE_URL + "/login")' in script
    assert 'page.locator("#pw").describe("Password field").fill(PASSWORD)' in script
    assert 'expect(page.locator("#menu")).to_be_visible()' in script
    assert "step(" not in script


def test_the_text_of_the_ai_is_kept_until_a_step_changes():
    steps = read_script(AI_SCRIPT)
    assert script_for("Add staff", steps, AI_SCRIPT) == (AI_SCRIPT, "ai")
    steps[1]["selector"] = "#full-name"
    script, by = script_for("Add staff", steps, AI_SCRIPT)
    assert by == "ai_corrected" and '"#full-name"' in script and read_script(script) == steps


def test_a_step_a_script_cannot_hold_gets_no_script():
    assert write_script("Old", [{"action": "click", "target": "#a", "secret_refs": {}}]) is None


def test_the_script_decides_what_runs():
    script = 'page.goto(BASE_URL + "/a")\nexpect(page).to_have_title("A {x}")\npage.fill("#n", f"QA {UNIQUE}")'
    scenario = compile_browser_scenario({"script": script, "steps": [{"action": "navigate", "url": "/other"}]}, base_url="https://x.test")
    assert [s.action for s in scenario.steps] == ["navigate", "assert_title", "fill"]
    assert scenario.steps[0].params["url"] == "/a"
    assert scenario.steps[2].params["value"][3:].isdigit()  # the same new number as in every other test
    with pytest.raises(BrowserScenarioError):
        compile_browser_scenario({"script": "import os", "steps": [{"action": "navigate", "url": "/"}]}, base_url="https://x.test")


def _answer(*scripts):
    base = {"title": "Open it", "description": "Opens the page", "category": "navigation", "priority": "P1", "severity": "high",
            "target_route": "/shop", "expected_result": "It opens"}
    return {"test_cases": [{**base, "test_case_id": f"FE-00{n}", "script": s} for n, s in enumerate(scripts, 1)]}


def test_one_bad_script_of_the_ai_costs_only_its_own_test():
    pages = [DiscoveredPage(project_id=1, url="https://x.test/shop", route_path="/shop", title="Shop", interactive_elements={})]
    good = 'def test_shop(page):\n    page.goto(BASE_URL + "/shop")\n    expect(page).to_have_title("Shop")\n'
    cases = validate_frontend_generation(_answer("import os\nos.remove('x')", good), pages)
    assert [c.test_case_id for c in cases] == ["FE-002"]
    assert cases[0].script == good and [s.action for s in cases[0].steps] == ["navigate", "assert_title"]
    with pytest.raises(TestValidationError, match="cannot be imported"):
        validate_frontend_generation(_answer("import os"), pages)
