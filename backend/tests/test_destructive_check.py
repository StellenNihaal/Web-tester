"""Which frontend tests change data on the website, and the user's own choice."""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.database.session import SessionLocal
from app.models.test_case import TestCase
from app.services.destructive_check import destructive_reason


def _step(action: str, name: str = "", value: str | None = None, url: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(action=action, name=name, value=value, url=url, selector=None)


STAFF_FORM = [
    _step("navigate", url="/staff/create"),
    _step("fill", "Name field", "Ann"),
    _step("fill", "Password field", "Secret123!"),
    _step("fill", "Confirm password field", "Other123!"),
    _step("click", "Save button"),
    _step("assert_url", url="/staff/create"),
]


@pytest.mark.parametrize(
    ("title", "steps", "route", "destructive"),
    [
        # A refused form saves nothing, even with a password field on it.
        ("Reject staff creation when passwords do not match", STAFF_FORM, "/staff/create", False),
        ("Create a new staff member with valid details", STAFF_FORM, "/staff/create", True),
        ("Change my password", [_step("fill", "New password field", "x")], "/settings", True),
        ("Update profile email", [_step("fill", "Email field", "a@b.c")], "/profile", True),
        ("Log in", [_step("fill", "Password", "{{AUTH_PASSWORD}}"), _step("click", "Sign in")], "/profile", False),
        ("Call the next visitor", [_step("click", "Next call button")], "/calls", True),
        ("Approve a leave request", [_step("click", "Approve button")], "/leaves", True),
        ("Archive a ticket", [_step("click", "Archive")], "/tickets", True),
        ("Send a test SMS", [_step("click", "Send test SMS button")], "/sms", True),
        ("Delete a staff member", [_step("click", "Delete staff")], "/staff", True),
        ("Reset the filters", [_step("select", "Status filter"), _step("click", "Reset filters button")], "/list", False),
        ("Open the archived tickets tab", [_step("click", "Archived tab")], "/tickets", False),
        ("Toggle theme", [_step("click", "Theme toggle button")], "/dashboard", False),
        ("Filter staff by role", [_step("select", "Role filter dropdown")], "/staff", False),
    ],
)
def test_what_counts_as_destructive(title: str, steps: list, route: str, destructive: bool) -> None:
    reason = destructive_reason(title, steps, "authenticated", route)
    assert (reason is not None) is destructive, reason


def test_the_users_choice_is_kept_and_the_test_stays_ready(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ALLOW_LOCAL_TARGETS", True)
    project = client.post(
        "/api/v1/projects",
        json={"name": "Destructive Choice Project", "base_url": "https://app.example.com", "allowed_domains": ["app.example.com"]},
    )
    assert project.status_code == 201
    project_id = project.json()["id"]
    try:
        with SessionLocal() as db:
            tc = TestCase(
                project_id=project_id,
                module_type="frontend",
                title="[FE-001] Filter staff",
                description="Filter the staff list",
                category="ui_interaction",
                severity="medium",
                target_identifier="/staff",
                is_destructive=False,
                structured_definition={"schema_version": "1.0", "test_case_id": "FE-001", "priority": "P1",
                                       "preconditions": [], "start_url": "/staff",
                                       "steps": [{"action": "navigate", "url": "/staff"}]},
                expected_result="The list is filtered",
                approval_status="approved",
                version=1,
                created_by_ai=True,
            )
            db.add(tc)
            db.commit()
            tc_id = tc.id

        res = client.patch(f"/api/v1/test-cases/{tc_id}", json={"is_destructive": True})
        assert res.status_code == 200
        body = res.json()
        assert body["is_destructive"] is True
        assert body["approval_status"] == "approved" and body["version"] == 1
        assert body["structured_definition"]["destructive_set_by"] == "user"
        assert body["structured_definition"]["destructive_reason"] == "You marked it as destructive."

        # Editing the steps later keeps the user's choice.
        new_def = {**body["structured_definition"], "destructive_set_by": None, "destructive_reason": "forged"}
        res = client.patch(f"/api/v1/test-cases/{tc_id}", json={"structured_definition": new_def})
        assert res.status_code == 200
        assert res.json()["structured_definition"]["destructive_set_by"] == "user"
        assert res.json()["structured_definition"]["destructive_reason"] == "You marked it as destructive."
    finally:
        client.delete(f"/api/v1/projects/{project_id}")
