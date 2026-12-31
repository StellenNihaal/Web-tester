from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from app.config import settings
from app.database.session import SessionLocal
from app.models.reporting import AuditLog


def test_security_headers_present(client: TestClient) -> None:
    resp = client.get("/health")
    assert resp.headers.get("x-content-type-options") == "nosniff"
    assert resp.headers.get("x-frame-options") == "DENY"
    assert resp.headers.get("referrer-policy") == "no-referrer"


def test_project_level_access_control_and_audit_logs(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    signed_in_as,
) -> None:
    monkeypatch.setattr(settings, "ALLOW_LOCAL_TARGETS", True)

    owner_headers = signed_in_as("owner@example.com")
    other_headers = signed_in_as("other@example.com")

    create_resp = client.post(
        "/api/v1/projects",
        headers=owner_headers,
        json={
            "name": "Isolated Owner Project",
            "base_url": "https://app.example.com",
            "allowed_domains": ["app.example.com"],
        },
    )
    assert create_resp.status_code == 201
    project_id = create_resp.json()["id"]

    try:
        # Owner can read project
        assert client.get(f"/api/v1/projects/{project_id}", headers=owner_headers).status_code == 200

        # Non-owner gets 403 Forbidden across project, test-cases, and reports
        assert client.get(f"/api/v1/projects/{project_id}", headers=other_headers).status_code == 403
        assert (
            client.get(f"/api/v1/projects/{project_id}/test-cases", headers=other_headers).status_code
            == 403
        )
        assert (
            client.get(f"/api/v1/projects/{project_id}/reports", headers=other_headers).status_code
            == 403
        )

        # Audit log recorded for project creation
        db = SessionLocal()
        try:
            audit = (
                db.query(AuditLog)
                .filter(
                    AuditLog.project_id == project_id,
                    AuditLog.action == "project.created",
                )
                .first()
            )
            assert audit is not None
        finally:
            db.close()

        # Production mode requires a session too
        monkeypatch.setattr(settings, "APP_ENV", "production")
        unauth = TestClient(client.app).get(f"/api/v1/projects/{project_id}")
        assert unauth.status_code == 401
    finally:
        monkeypatch.setattr(settings, "APP_ENV", "development")
        client.delete(f"/api/v1/projects/{project_id}", headers=owner_headers)


def test_docker_compose_yaml_valid() -> None:
    compose_path = Path(__file__).resolve().parents[2] / "docker-compose.yml"
    data = yaml.safe_load(compose_path.read_text(encoding="utf-8"))
    assert "services" in data
    assert {"mysql", "redis", "backend", "frontend-worker", "backend-worker", "frontend"}.issubset(
        set(data["services"].keys())
    )


def test_docker_images_have_a_browser_and_few_jobs_at_a_time() -> None:
    root = Path(__file__).resolve().parents[2]
    for name in ("backend", "worker"):  # the API opens one for logins
        assert "playwright install chromium" in (root / "docker" / f"{name}.Dockerfile").read_text(encoding="utf-8")
    services = yaml.safe_load((root / "docker-compose.yml").read_text(encoding="utf-8"))["services"]
    for name in ("frontend-worker", "backend-worker"):
        assert "--concurrency=${WORKER_CONCURRENCY:-1} " in services[name]["command"]
