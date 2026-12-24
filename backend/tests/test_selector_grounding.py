import json

import pytest
from playwright.sync_api import sync_playwright

from app.automation.playwright_services import ActionExecutor
from app.models.discovery import DiscoveredPage
from app.models.project import Project
from app.services.prompt_templates import build_frontend_prompt
from app.services.test_validator import validate_frontend_generation

# As the crawler saved a Livewire form: the fields have no name, only wire:model; the button says "Create".
FIELDS = [
    {"tag": "input", "type": "text", "name": None, "placeholder": "Enter service name", "visible": True,
     "selector": 'input[wire\\:model="name"]'},
    {"tag": "input", "type": "text", "name": None, "near_text": "Acronym", "visible": True,
     "selector": 'input[wire\\:model="acronym"]'},
]
CREATE = "div:nth-of-type(2) > form > div > button"


def _page(route: str, title: str, *, buttons: list[dict] | None = None, fields: list[dict] | None = None) -> DiscoveredPage:
    return DiscoveredPage(
        project_id=1, url=f"https://app.example.com{route}", route_path=route, title=title, requires_auth=True,
        http_status=200, navigation_links=[],
        interactive_elements={"forms": [{"index": 0, "fields": fields or []}], "buttons": buttons or []},
    )


PAGES = [
    _page("/category/create", "Service Create", fields=FIELDS,
          buttons=[{"selector": CREATE, "tag": "button", "text": "Create", "visible": True},
                   {"selector": "#logoutBtn", "tag": "button", "text": "Sign out", "in_menu": True}]),
    _page("/category", "Services", fields=[{"tag": "input", "type": "text", "placeholder": "Search", "visible": True,
                                            "selector": "#search"}]),
]


def _case(steps: list[dict], **extra) -> dict:
    return {
        "test_case_id": "FE-001", "title": "Create a new service category", "description": "Adds a category",
        "category": "functional", "priority": "P0", "severity": "critical", "target_route": "/category/create",
        "steps": steps, "expected_result": "The category is listed", **extra,
    }


def test_a_guessed_field_and_save_button_become_the_crawled_ones() -> None:
    steps = [
        {"action": "navigate", "url": "/category/create"},
        {"action": "fill", "selector": 'input[name="name"]', "value": "QA category", "target_description": "Category name field"},
        {"action": "fill", "selector": "#acronym_input", "value": "QA", "target_description": "Acronym field"},
        {"action": "click", "selector": 'button[type="submit"]', "target_description": "Save button"},
        {"action": "navigate", "url": "/category"},
        {"action": "fill", "selector": "#search", "value": "QA category", "target_description": "Search field"},
        {"action": "assert_text", "selector": "body", "expected_text": "QA category"},
    ]
    case = validate_frontend_generation(json.dumps({"test_cases": [_case(steps)]}), PAGES, environment="staging")[0]

    by_action = [(s.action, s.selector) for s in case.steps]
    assert ("fill", 'input[wire\\:model="name"]') in by_action  # same name, how the website names it
    assert ("fill", 'input[wire\\:model="acronym"]') in by_action  # found by its label "Acronym"
    assert ("click", CREATE) in by_action  # the form's only sending button says "Create"
    assert ("fill", "#search") in by_action  # right already: left as it was
    repaired = next(s for s in case.steps if s.selector == 'input[wire\\:model="name"]')
    assert repaired.alternative_selectors == ['input[name="name"]']  # the guess stays as a last resort


def test_a_guess_that_could_mean_two_fields_is_left_alone() -> None:
    two = [{**FIELDS[0], "placeholder": "Name"}, {**FIELDS[1], "near_text": "Name"}]
    pages = [_page("/category/create", "Service Create", fields=two), PAGES[1]]
    steps = [{"action": "fill", "selector": "#nm", "value": "x", "target_description": "Name field"},
             {"action": "assert_url", "url": "/category/create"}]
    case = validate_frontend_generation(json.dumps({"test_cases": [_case(steps)]}), pages, environment="staging")[0]
    assert case.steps[0].selector == "#nm"


def test_later_parts_describe_the_pages_without_tests_yet() -> None:
    project = Project(name="P", base_url="https://app.example.com", environment_type="staging")
    pages = [_page(f"/form{n}", f"Form {n}", fields=FIELDS) for n in range(14)]

    def detailed(prompt: str) -> set[str]:
        lines = prompt.splitlines()
        data = json.loads(lines[next(n for n, line in enumerate(lines) if line.startswith("ACTUAL_WEBSITE_OBSERVATIONS")) + 1])
        return {p["route_path"] for p in data["discovered_pages"] if "interactive_elements" in p}

    first = detailed(build_frontend_prompt(project, pages, [], max_cases=15))
    assert len(first) == 12
    covered = [f"Test of {route} ({route})" for route in sorted(first)]
    second = detailed(build_frontend_prompt(project, pages, [], max_cases=15, already_covered=covered))
    assert {p.route_path for p in pages} - first <= second  # the 2 left out the first time are described now


@pytest.fixture(scope="module")
def page():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        yield browser.new_page()
        browser.close()


def test_a_missing_named_field_is_found_by_its_livewire_name(page) -> None:
    page.set_content('<form><input wire:model.live="name"><input wire:model="email"></form>')
    ctx = {"secret_map": {}, "action_timeout_ms": 3000, "timeout_ms": 3000, "element_timeout_ms": 3000,
           "remember": set(), "base_url": "https://app.example.com", "healing_log": []}
    ActionExecutor.fill(page, {"action": "fill", "selector": 'input[name="name"]', "value": "Ann"}, ctx)
    assert page.locator('input[wire\\:model\\.live="name"]').input_value() == "Ann"
    assert ctx["healing_log"][-1]["healed_locator"] == 'input[wire\\:model\\.live="name"]'
