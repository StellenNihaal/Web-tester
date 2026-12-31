import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.database.session import SessionLocal
from app.models.test_case import TestCase
from app.services.test_review import TestReviewService


def test_review_edit_invalidation_and_batch_approval_flow(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "ALLOW_LOCAL_TARGETS", True)

    proj_resp = client.post(
        "/api/v1/projects",
        json={
            "name": "Review Approval Project",
            "base_url": "https://app.example.com",
            "allowed_domains": ["app.example.com"],
        },
    )
    assert proj_resp.status_code == 201
    project_id = proj_resp.json()["id"]

    try:
        db = SessionLocal()
        try:
            fe_case = TestCase(
                project_id=project_id,
                module_type="frontend",
                title="[FE-001] Home loads",
                description="Verify home page renders",
                category="navigation",
                severity="medium",
                target_identifier="/",
                is_destructive=False,
                structured_definition={
                    "schema_version": "1.0",
                    "test_case_id": "FE-001",
                    "priority": "P1",
                    "preconditions": [],
                    "start_url": "/",
                    "steps": [{"action": "navigate", "url": "/"}],
                },
                expected_result="Home renders",
                approval_status="pending",
                version=1,
                created_by_ai=True,
            )
            be_safe = TestCase(
                project_id=project_id,
                module_type="backend",
                title="[BE-001] List items",
                description="GET /items returns 200",
                category="functional",
                severity="high",
                target_identifier="GET /items",
                is_destructive=False,
                structured_definition={
                    "schema_version": "1.0",
                    "test_case_id": "BE-001",
                    "priority": "P1",
                    "preconditions": [],
                    "request": {"method": "GET", "path": "/items"},
                    "assertions": {"expected_status_codes": [200]},
                },
                expected_result="HTTP 200",
                approval_status="pending",
                version=1,
                created_by_ai=True,
            )
            be_destructive = TestCase(
                project_id=project_id,
                module_type="backend",
                title="[BE-002] Delete item",
                description="DELETE /items/1",
                category="destructive",
                severity="critical",
                target_identifier="DELETE /items/1",
                is_destructive=True,
                structured_definition={
                    "schema_version": "1.0",
                    "test_case_id": "BE-002",
                    "priority": "P0",
                    "preconditions": [],
                    "request": {"method": "DELETE", "path": "/items/1"},
                    "assertions": {"expected_status_codes": [204]},
                },
                expected_result="HTTP 204",
                approval_status="pending",
                version=1,
                created_by_ai=True,
            )
            db.add_all([fe_case, be_safe, be_destructive])
            db.commit()
            db.refresh(fe_case)
            db.refresh(be_safe)
            db.refresh(be_destructive)
            fe_id, be_safe_id, be_dest_id = fe_case.id, be_safe.id, be_destructive.id
        finally:
            db.close()

        # 1. Separate module listing
        fe_list = client.get(f"/api/v1/projects/{project_id}/test-cases?module_type=frontend")
        be_list = client.get(f"/api/v1/projects/{project_id}/test-cases?module_type=backend")
        assert len(fe_list.json()) == 1
        assert len(be_list.json()) == 2

        # 2. Individual approval
        app_fe = client.post(f"/api/v1/test-cases/{fe_id}/approve", json={})
        assert app_fe.status_code == 200
        assert app_fe.json()["approval_status"] == "approved"
        assert app_fe.json()["version"] == 1
        assert app_fe.json()["approved_at"] is not None

        # 3. An edited test is approved by itself and gets a new version
        edit_fe = client.patch(
            f"/api/v1/test-cases/{fe_id}",
            json={"priority": "P0", "expected_result": "Home renders with nav"},
        )
        assert edit_fe.status_code == 200
        assert edit_fe.json()["version"] == 2
        assert edit_fe.json()["approval_status"] == "approved"
        assert edit_fe.json()["approved_at"] is not None
        assert edit_fe.json()["structured_definition"]["priority"] == "P0"

        # 4. The gate still refuses a test that is not approved, such as a rejected one
        assert client.post(f"/api/v1/test-cases/{fe_id}/reject", json={}).status_code == 200
        db = SessionLocal()
        try:
            with pytest.raises(PermissionError):
                TestReviewService(db).verify_approved_for_execution(project_id, "frontend", [fe_id])
        finally:
            db.close()

        # 5. Re-approve FE test
        reapp_fe = client.post(f"/api/v1/test-cases/{fe_id}/approve", json={})
        assert reapp_fe.status_code == 200
        assert reapp_fe.json()["approval_status"] == "approved"
        assert reapp_fe.json()["version"] == 2

        # 5b. Script and steps always say the same, whichever is changed
        definition = reapp_fe.json()["structured_definition"]
        assert 'page.goto(BASE_URL + "/' in definition["script"]
        steps = [*definition["steps"], {"action": "click", "selector": "#go"}]
        by_steps = client.patch(f"/api/v1/test-cases/{fe_id}", json={"structured_definition": {**definition, "steps": steps}}).json()
        assert 'page.locator("#go").click()' in by_steps["structured_definition"]["script"]
        changed = by_steps["structured_definition"]["script"].replace("#go", "#start")
        by_script = client.patch(
            f"/api/v1/test-cases/{fe_id}", json={"structured_definition": {**by_steps["structured_definition"], "script": changed}}
        ).json()
        assert by_script["structured_definition"]["steps"][-1]["selector"] == "#start"
        assert by_script["structured_definition"]["script_by"] == "user" and by_script["approval_status"] == "approved"
        evil = {**by_script["structured_definition"], "script": changed + "\nimport os\n"}
        refused = client.patch(f"/api/v1/test-cases/{fe_id}", json={"structured_definition": evil})
        assert refused.status_code in (400, 422) and "cannot be imported" in refused.text

        # 6. Destructive test requires explicit confirmation
        blocked_dest = client.post(f"/api/v1/test-cases/{be_dest_id}/approve", json={"confirm_destructive": False})
        assert blocked_dest.status_code == 400

        # 7. Reject destructive test
        rej_dest = client.post(
            f"/api/v1/test-cases/{be_dest_id}/reject",
            json={"reason": "Not ready for staging"},
        )
        assert rej_dest.status_code == 200
        assert rej_dest.json()["approval_status"] == "rejected"

        # 8. Batch approve safe backend test
        batch_resp = client.post(
            f"/api/v1/projects/{project_id}/test-cases/batch-approve",
            json={"test_case_ids": [be_safe_id], "confirm_destructive": False},
        )
        assert batch_resp.status_code == 200
        assert batch_resp.json()["approved_count"] == 1

        # 9. Execution gate accepts approved v2 frontend and approved backend
        db = SessionLocal()
        try:
            ready_fe = TestReviewService(db).verify_approved_for_execution(project_id, "frontend", [fe_id])
            ready_be = TestReviewService(db).verify_approved_for_execution(project_id, "backend", [be_safe_id])
            assert [c.id for c in ready_fe] == [fe_id]
            assert [c.id for c in ready_be] == [be_safe_id]
        finally:
            db.close()
    finally:
        client.delete(f"/api/v1/projects/{project_id}")
