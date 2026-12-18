"""Every crawl is its own batch: own pages, own page categories, own test cases."""
import http.server
import json
import threading
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.database.session import SessionLocal
from app.models.execution import TestResult as ResultRow, TestRun as RunRow
from app.models.test_case import TestCase as CaseRow
from app.schemas.test_generation import FrontendGeneratedCase
from app.schemas.test_review import TestCaseUpdate as CaseUpdate
from app.services.page_classifier import classify_page
from app.services.test_generator import GeminiClient
from app.workers import jobs_worker


@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch):
    """A local website whose list of pages the test can change between crawls."""
    monkeypatch.setattr(settings, "ALLOW_LOCAL_TARGETS", True)
    state = SimpleNamespace(routes=[], url="")

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:
            return

        def do_GET(self) -> None:
            known = self.path in ["/", *state.routes]
            links = "".join(f'<a href="{r}">{r}</a>' for r in state.routes)
            self.send_response(200 if known else 404)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(f"<html><title>{self.path}</title><h1>{self.path}</h1>{links}</html>".encode())

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state.url = f"http://127.0.0.1:{server.server_port}"
    yield state
    server.shutdown()
    server.server_close()


@pytest.fixture
def new_project(client: TestClient, site):
    created: list[int] = []

    def create() -> int:
        response = client.post(
            "/api/v1/projects",
            json={"name": "Crawl batches", "base_url": site.url, "allowed_domains": ["127.0.0.1"]},
        )
        assert response.status_code == 201, response.text
        created.append(response.json()["id"])
        return created[-1]

    yield create
    for project_id in created:
        assert client.delete(f"/api/v1/projects/{project_id}").status_code == 204


@pytest.fixture
def crawl(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("app.api.jobs.crawl_website_job_task.delay", lambda *_: SimpleNamespace(id="crawl"))
    monkeypatch.setattr(jobs_worker.generate_frontend_tests_job_task, "delay", lambda *_: SimpleNamespace(id="gen"))

    def run(project_id: int, **options) -> dict:
        job = client.post(f"/api/v1/projects/{project_id}/jobs/discover", json={"timeout_ms": 5000, **options})
        assert job.status_code == 202, job.text
        return jobs_worker.execute_crawl_job_sync(job.json()["id"])

    return run


def _routes(client: TestClient, project_id: int, batch_id: int | None = None) -> dict[str, str]:
    query = f"?crawl_batch_id={batch_id}" if batch_id else ""
    pages = client.get(f"/api/v1/projects/{project_id}/frontend/pages{query}").json()
    return {p["route_path"]: p["category"] for p in pages}


def _ai_answer(*routes: str) -> str:
    return json.dumps(
        {
            "test_cases": [
                {
                    "test_case_id": f"FE-{i:03d}",
                    "title": f"Heading of {route}",
                    "description": "Checks the heading",
                    "category": "UI Interaction",
                    "priority": "P2",
                    "severity": "low",
                    "target_route": route,
                    "steps": [
                        {"action": "navigate", "url": route},
                        {"action": "wait_for_text", "value": route},
                    ],
                    "expected_result": "The heading is shown",
                }
                for i, route in enumerate(routes, start=1)
            ]
        }
    )


def test_each_crawl_keeps_its_own_pages_categories_and_tests(
    client: TestClient, site, new_project, crawl, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_id = new_project()
    site.routes = ["/pricing", "/blog/post"]
    first = crawl(project_id, generate_tests=True)
    # The website changes and is crawled again before the tests of the first crawl were generated.
    site.routes = ["/pricing", "/contact"]
    second = crawl(project_id)
    assert first["crawl_batch_id"] != second["crawl_batch_id"]

    assert _routes(client, project_id, first["crawl_batch_id"]) == {
        "/": "home", "/pricing": "pricing", "/blog/post": "resources",
    }
    newest = {"/": "home", "/pricing": "pricing", "/contact": "contact"}
    assert _routes(client, project_id, second["crawl_batch_id"]) == newest
    assert _routes(client, project_id) == newest

    prompts: list[str] = []

    def fake_ai(self, system_prompt: str, user_prompt: str) -> str:
        prompts.append(user_prompt)
        return _ai_answer("/blog/post")

    monkeypatch.setattr(GeminiClient, "generate_json", fake_ai)
    generated = jobs_worker.execute_generate_frontend_job_sync(first["generation_job_id"])
    assert "/blog/post" in prompts[0] and "/contact" not in prompts[0]

    with SessionLocal() as db:
        cases = db.query(CaseRow).filter(CaseRow.id.in_(generated["test_case_ids"])).all()
        assert {c.crawl_batch_id for c in cases} == {first["crawl_batch_id"]}
        assert {c.target_identifier for c in cases} == {"/", "/pricing", "/blog/post"}
        assert {c.category for c in cases} == {"navigation", "ui_interaction"}

    batches = client.get(f"/api/v1/projects/{project_id}/frontend/crawl-batches").json()
    assert [(b["number"], b["id"], b["test_case_count"]) for b in batches] == [
        (2, second["crawl_batch_id"], 0),
        (1, first["crawl_batch_id"], 3),
    ]
    assert batches[1]["page_categories"] == {"home": 1, "pricing": 1, "resources": 1}
    assert batches[1]["page_count"] == 3


def test_each_generation_is_its_own_test_batch(
    client: TestClient, site, new_project, crawl, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_id, other = new_project(), new_project()
    site.routes = ["/pricing", "/contact"]
    crawl_id = crawl(project_id)["crawl_batch_id"]
    monkeypatch.setattr("app.api.jobs.generate_frontend_tests_job_task.delay", lambda *_: SimpleNamespace(id="gen"))

    def generate(*routes: str) -> dict:
        monkeypatch.setattr(GeminiClient, "generate_json", lambda *_: _ai_answer(*routes))
        job = client.post(f"/api/v1/projects/{project_id}/jobs/generate-frontend", json={})
        return jobs_worker.execute_generate_frontend_job_sync(job.json()["id"])

    first, second = generate("/pricing", "/contact"), generate("/pricing")

    def batches(project: int, module: str) -> list[tuple]:
        rows = client.get(f"/api/v1/projects/{project}/test-batches?module_type={module}").json()
        return [(b["number"], b["id"], b["crawl_batch_id"], b["test_case_count"]) for b in rows]

    assert batches(project_id, "frontend") == [
        (2, second["job_id"], crawl_id, 1),
        (1, first["job_id"], crawl_id, 2),
    ]
    assert batches(project_id, "backend") == [] and batches(other, "frontend") == []
    cases = client.get(f"/api/v1/projects/{project_id}/test-cases").json()
    assert [c["generation_job_id"] for c in cases] == [first["job_id"]] * 2 + [second["job_id"]]

    # Runs are named after the batches of their tests: from the results, or from the job while they wait.
    ids = [c["id"] for c in cases]
    client.post(f"/api/v1/projects/{project_id}/test-cases/batch-approve", json={"test_case_ids": ids})
    monkeypatch.setattr("app.api.jobs.run_frontend_tests_job_task.delay", lambda *_: SimpleNamespace(id="run"))
    waiting = client.post(f"/api/v1/projects/{project_id}/jobs/run-frontend", json={"test_case_ids": ids[2:]}).json()
    with SessionLocal() as db:
        owner = db.get(RunRow, waiting["result_reference"]["run_id"]).created_by
        for tests in ([ids[0], ids[2]], []):
            run = RunRow(project_id=project_id, module_type="frontend", status="completed", created_by=owner)
            run.results = [ResultRow(test_case_id=t, status="passed") for t in tests]
            db.add(run)
            db.flush()
        db.commit()
    runs = client.get(f"/api/v1/projects/{project_id}/frontend/runs").json()
    assert [r["test_batch_numbers"] for r in runs] == [[], [1, 2], [2]]
    assert client.get(f"/api/v1/runs/{runs[1]['id']}").json()["test_batch_numbers"] == [1, 2]


def test_automatic_limits_find_every_kind_of_page_once(client: TestClient, site, new_project, crawl) -> None:
    project_id = new_project()
    records = [f"/staff/view/{i}" for i in range(1, 31)]
    posts = [f"/blog/post-{chr(97 + i)}" for i in range(20)]
    site.routes = ["/staff", *records, *posts, "/staff/create"]
    # The limits that are sent as well do not count.
    result = crawl(project_id, auto_limits=True, max_pages=1, max_depth=0)
    routes = set(_routes(client, project_id))
    assert {"/", "/staff", "/staff/create"} <= routes
    assert len(routes & set(records)) == 1 and 2 <= len(routes & set(posts)) <= 8
    assert result["pages_left"] is False

    assert crawl(project_id, max_pages=5)["pages_left"] is True
    assert len(_routes(client, project_id)) == 5


def test_the_automatic_limits_fit_into_the_crawl_job() -> None:
    from app.services.route_discovery import CrawlConfig

    cfg = CrawlConfig.automatic()
    assert cfg.max_pages == 300
    # Visitor part, signed-in part, and the check which pages need the login; the rest is for signing in.
    longest = cfg.max_duration_s + 2 * cfg.max_visitor_duration_s
    assert longest + 180 <= jobs_worker.crawl_website_job_task.soft_time_limit
    assert jobs_worker.crawl_website_job_task.time_limit < 3600  # Redis hands the job out again after an hour


def test_a_test_for_another_batch_page_is_refused(
    client: TestClient, site, new_project, crawl, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_id = new_project()
    site.routes = ["/blog"]
    crawl(project_id)
    site.routes = ["/contact"]
    second = crawl(project_id)

    # /blog exists in the project, but not in the batch the tests are generated for.
    monkeypatch.setattr(GeminiClient, "generate_json", lambda *_: _ai_answer("/blog"))
    monkeypatch.setattr("app.api.jobs.generate_frontend_tests_job_task.delay", lambda *_: SimpleNamespace(id="gen"))
    job = client.post(
        f"/api/v1/projects/{project_id}/jobs/generate-frontend", json={"crawl_batch_id": second["crawl_batch_id"]}
    )
    result = jobs_worker.execute_generate_frontend_job_sync(job.json()["id"])
    assert result["status"] == "failed" and "undiscovered route '/blog'" in result["error"]
    assert client.get(f"/api/v1/projects/{project_id}/test-cases").json() == []


def test_a_batch_of_another_project_cannot_be_used(client: TestClient, site, new_project, crawl) -> None:
    own, other = new_project(), new_project()
    batch_id = crawl(other)["crawl_batch_id"]
    refused = client.post(f"/api/v1/projects/{own}/jobs/generate-frontend", json={"crawl_batch_id": batch_id})
    assert refused.status_code == 404
    assert _routes(client, own, batch_id) == {}


@pytest.mark.parametrize(
    ("route", "extra", "expected"),
    [
        ("/", {}, "home"),
        ("/en", {}, "home"),
        ("/en-us/pricing?plan=pro", {}, "pricing"),
        ("/products/on-premises", {}, "product"),
        ("/solutions/customer-support", {}, "solutions"),
        ("/blog/how-pricing-works", {}, "resources"),
        ("/request-demo", {}, "contact"),
        ("/privacy-policy", {}, "legal"),
        ("/about-us", {}, "company"),
        ("/sign-in", {}, "authentication"),
        ("/digital-registers", {}, "other"),
        ("/start", {"forms": [{"fields": [{"type": "password"}]}]}, "authentication"),
        ("/settings", {"access": "authenticated", "forms": [{"fields": [{"type": "password"}]}]}, "signed_in"),
        ("/pricing", {"discovery_status": "failed"}, "error"),
    ],
)
def test_page_categories(route: str, extra: dict, expected: str) -> None:
    page = SimpleNamespace(route_path=route, http_status=200, interactive_elements=extra)
    assert classify_page(page) == expected


def test_error_pages_and_category_spelling() -> None:
    assert classify_page(SimpleNamespace(route_path="/blog", http_status=404, interactive_elements={})) == "error"
    case = json.loads(_ai_answer("/"))["test_cases"][0]
    assert FrontendGeneratedCase.model_validate(case).category == "ui_interaction"
    assert CaseUpdate(category="Form-Validation").category == "form_validation"
