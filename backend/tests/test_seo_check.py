"""SEO check: the fixed rules, and the whole way from the button to the downloaded report on a local website."""
import gzip
import http.server
import io
import json
import threading
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.config import settings
from app.database.session import SessionLocal
from app.models.discovery import CrawlBatch, DiscoveredPage
from app.models.project import Project
from app.models.reporting import AuditLog
from app.models.seo import SeoReport
from app.services.seo_checker import SeoCheckService
from app.services.seo_rules import RULES, LinkResult, PageFacts, SiteFacts, evaluate, robots_allows
from app.workers import jobs_worker

SITE = "https://shop.example.com"


def _page(path: str = "/shoes", **changes) -> PageFacts:
    """A page without any problem, apart from the changes."""
    url = SITE + path
    values = {
        "url": url,
        "final_url": url,
        "title": f"Running shoes for everybody {path}",
        "description": f"Light running shoes for every distance, with free delivery and returns. {path}",
        "h1s": ["Running shoes"],
        "canonicals": [url],
        "og_title": "Running shoes",
        "og_image": f"{SITE}/shoes.png",
        "json_ld": 1,
        "load_ms": 900,
    }
    return PageFacts(**{**values, **changes})


def _site(*paths: str, **changes) -> SiteFacts:
    values = {
        "start_url": SITE,
        "is_live": True,
        "robots_status": 200,
        "robots_text": "User-agent: *\nDisallow:",
        "sitemap_state": "ok",
        "sitemap_complete": True,
        "sitemap_pages": [SITE + p for p in paths or ("/shoes",)],
        "known_links": {SITE + p for p in paths or ("/shoes",)},
    }
    return SiteFacts(**{**values, **changes})


def _codes(result: dict) -> set[str]:
    return {p["code"] for p in result["problems"]}


def test_a_good_page_has_no_problem_and_full_score() -> None:
    result = evaluate([_page()], _site())
    assert result["problems"] == []
    assert result["score"] == 100


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"status": 500}, "page_error"),
        ({"title": ""}, "title_missing"),
        ({"title": "x" * 61}, "title_long"),
        ({"title": "Shoes"}, "title_short"),
        ({"description": ""}, "description_missing"),
        ({"description": "x" * 161}, "description_long"),
        ({"description": "Shoes"}, "description_short"),
        ({"h1s": []}, "h1_missing"),
        ({"h1s": ["A", "B"]}, "h1_several"),
        ({"robots_meta": ["index, NOINDEX"]}, "hidden_from_google"),
        ({"robots_header": "googlebot: noindex"}, "hidden_from_google"),
        ({"canonicals": []}, "canonical_missing"),
        ({"canonicals": [f"{SITE}/a", f"{SITE}/b"]}, "canonical_several"),
        ({"canonicals": [SITE]}, "canonical_other_page"),
        ({"og_image": ""}, "sharing_missing"),
        ({"json_ld": 0}, "structured_data_missing"),
        ({"json_ld_errors": 1}, "structured_data_broken"),
        ({"images_without_alt": ["a.png"]}, "image_alt_missing"),
        ({"large_images": [("a.png", 900)]}, "image_large"),
        ({"load_ms": 3000}, "could_be_faster"),
        ({"load_ms": 4100}, "slow"),
        ({"layout_shift": 0.2}, "jumps_a_little"),
        ({"layout_shift": 0.3}, "jumps"),
        ({"viewport": False, "too_wide": True}, "no_viewport"),
        ({"too_wide": True}, "too_wide"),
    ],
)
def test_each_mistake_on_a_page_gives_exactly_its_own_problem(changes: dict, code: str) -> None:
    result = evaluate([_page(**changes)], _site())
    assert _codes(result) == {code}
    assert result["score"] < 100
    assert result["problems"][0]["pages"][0]["url"] == f"{SITE}/shoes"


@pytest.mark.parametrize(
    ("changes", "codes"),
    [
        ({"robots_status": 404, "robots_text": ""}, {"robots_missing"}),
        ({"robots_status": 503, "robots_text": ""}, {"robots_unavailable"}),
        ({"robots_text": "User-agent: *\nDisallow: /"}, {"blocked_by_robots"}),
        ({"sitemap_state": "missing", "sitemap_pages": []}, {"sitemap_missing"}),
        ({"sitemap_state": "broken", "sitemap_pages": []}, {"sitemap_broken"}),
        ({"sitemap_pages": []}, {"not_in_sitemap"}),
        ({"sitemap_pages": [], "sitemap_complete": False}, set()),
        ({"robots_status": None, "sitemap_state": "unknown", "sitemap_pages": []}, set()),
        ({"known_links": set()}, {"no_links_to_page"}),
    ],
)
def test_problems_of_the_whole_site(changes: dict, codes: set[str]) -> None:
    assert _codes(evaluate([_page()], _site(**changes))) == codes


def test_links_count_as_broken_only_after_a_clear_answer() -> None:
    page = _page(links=[f"{SITE}/{name}" for name in ("gone", "refused", "silent", "detour")])
    results = {
        f"{SITE}/gone": LinkResult(404),
        f"{SITE}/refused": LinkResult(403),
        f"{SITE}/silent": LinkResult(None),
        f"{SITE}/detour": LinkResult(200, redirects=3),
    }
    result = evaluate([page], _site("/shoes", "/gone", link_results=results))
    details = {p["code"]: p["pages"][0]["detail"] for p in result["problems"]}
    assert details == {
        "broken_link": f"{SITE}/gone",
        "long_redirect": f"{SITE}/detour",
        "sitemap_bad_address": "Answer 404",
    }


def test_broken_canonical_and_sharing_picture() -> None:
    page = _page(canonicals=[f"{SITE}/gone"])
    results = {f"{SITE}/gone": LinkResult(404), f"{SITE}/shoes.png": LinkResult(404)}
    assert _codes(evaluate([page], _site(link_results=results))) == {"canonical_broken", "sharing_image_broken"}


def test_same_texts_count_only_between_pages_google_shows() -> None:
    same = {"title": "The same title everywhere", "description": "d" * 80}
    pages = [
        _page("/a", **same),
        _page("/b", **{**same, "title": "THE SAME title everywhere"}),
        # A copy that says so, and a hidden login page, are no duplicates.
        _page("/a?sort=price", canonicals=[f"{SITE}/a"], **same),
        _page("/login", category="authentication", robots_meta=["noindex"], **same),
    ]
    result = evaluate(pages, _site("/a", "/b", "/login", "/a?sort=price"))
    assert _codes(result) == {"title_duplicate", "description_duplicate"}
    assert [p["url"] for p in result["problems"][0]["pages"]] == [f"{SITE}/a", f"{SITE}/b"]


def test_a_test_site_may_be_hidden_from_google() -> None:
    hidden = evaluate([_page(robots_meta=["noindex"])], _site(is_live=False, robots_text="User-agent: *\nDisallow: /"))
    assert hidden["score"] == 100
    assert "For a test site that is right" in hidden["notes"][0]
    visible = evaluate([_page()], _site(is_live=False))
    assert "nothing hides it from Google" in visible["notes"][0]


def test_secrets_in_addresses_are_not_stored() -> None:
    result = evaluate(
        [_page("/shoes?token=abc123", title="", description="", links=[f"{SITE}/x?api_key=abc123"])],
        _site(link_results={f"{SITE}/x?api_key=abc123": LinkResult(404)}),
    )
    del result["page_codes"]  # internal, never saved
    assert "broken_link" in _codes(result)
    assert "abc123" not in json.dumps(result)


@pytest.mark.parametrize(
    ("robots", "path", "allowed"),
    [
        ("", "/a", True),
        ("User-agent: *\nDisallow:", "/a", True),
        ("User-agent: *\nDisallow: /", "/a", False),
        ("User-agent: *\nDisallow: /a\nAllow: /a/b", "/a/b/c", True),  # the longer rule wins
        ("User-agent: *\nDisallow: /a\nAllow: /a", "/a", True),  # a tie is allowed
        ("User-agent: *\nDisallow: /*.pdf$", "/files/a.pdf", False),
        ("User-agent: *\nDisallow: /*.pdf$", "/files/a.pdf?x=1", True),
        ("User-agent: *\nDisallow: /*?sort=", "/shoes?sort=price", False),
        ("User-agent: *\nDisallow: /\n\nUser-agent: Googlebot\nDisallow: /private", "/a", True),
        ("User-agent: Googlebot\nUser-agent: Bingbot\nDisallow: /", "/a", False),
        ("User-agent: Bingbot\nDisallow: /", "/a", True),
        ("user-agent: * # all\n disallow: /a # no", "/a", False),
    ],
)
def test_robots_txt_is_read_like_google_does(robots: str, path: str, allowed: bool) -> None:
    assert robots_allows(robots, SITE + path) is allowed


def test_every_rule_is_explained() -> None:
    for code, rule in RULES.items():
        assert rule.severity in ("high", "medium", "low"), code
        assert all(len(text) > 10 for text in (rule.title, rule.why, rule.fix)), code


# --- The whole check on a local website --------------------------------------------------------


_GOOD = """<html><head><title>Garden tools for small gardens</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="Hand tools that last for years, made for balconies and small gardens.">
<link rel="canonical" href="{url}/"><meta property="og:title" content="Garden tools">
<meta property="og:image" content="/share.png">
<script type="application/ld+json">{{"@type": "Organization"}}</script></head>
<body><h1>Garden tools</h1><a href="/bad">Bad</a> <a href="/gone">Gone</a> <a href="/hop1">Hop</a>
<a href="/logout">Log out</a> <a href="https://other.example.org/x">Other</a> <a href="/refused">Refused</a></body></html>"""

_BAD = """<html><head><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><script type="application/ld+json">{broken</script></head>
<body><h2>No main heading</h2><img src="/big.png"><img src="/deco.png" alt="">
<div style="width:900px">wide</div><a href="/">Home</a></body></html>"""


@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "ALLOW_LOCAL_TARGETS", True)
    state = SimpleNamespace(url="", visited=[])
    redirects = {"/hop1": "/hop2", "/hop2": "/hop3", "/hop3": "/", "/account": "/login", "/away": "http://localhost:9/"}

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:
            return

        def _answer(self) -> None:
            state.visited.append((self.command, self.path))
            html = {
                "/": _GOOD.format(url=state.url),
                "/bad": _BAD,
                "/login": "<title>Log in</title><input type='password'>",
            }.get(self.path)
            kind, status, body = "text/html", 200, (html or "").encode()
            if self.path in redirects:
                self.send_response(302)
                self.send_header("Location", redirects[self.path])
                self.end_headers()
                return
            if self.path == "/robots.txt":
                kind, body = "text/plain", f"User-agent: *\nSitemap: {state.url}/pages.xml.gz".encode()
            elif self.path == "/pages.xml.gz":
                kind = "application/gzip"
                body = gzip.compress(
                    f"<urlset><url><loc>{state.url}/</loc></url><url><loc>{state.url}/old</loc></url></urlset>".encode()
                )
            elif self.path == "/big.png":
                kind, body = "image/png", b"\0" * 600 * 1024
            elif self.path in ("/share.png", "/deco.png"):
                kind = "image/png"
            elif self.path == "/refused":
                status = 403
            elif html is None:
                status = 404
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command == "GET":
                self.wfile.write(body)

        do_GET = do_HEAD = do_POST = _answer

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state.url = f"http://127.0.0.1:{server.server_port}"
    yield state
    server.shutdown()
    server.server_close()


@pytest.fixture
def project(client: TestClient, site, monkeypatch: pytest.MonkeyPatch):
    """A live project with one crawl: two public pages, one behind the login, one that moved there."""
    monkeypatch.setattr("app.api.jobs.seo_check_job_task.delay", lambda *_: SimpleNamespace(id="seo"))
    response = client.post(
        "/api/v1/projects",
        json={
            "name": "SEO <check>",
            "base_url": site.url,
            "allowed_domains": ["127.0.0.1"],
            "environment_type": "production",
        },
    )
    assert response.status_code == 201, response.text
    project_id = response.json()["id"]
    with SessionLocal() as db:
        batch = CrawlBatch(project_id=project_id, start_url=site.url, page_count=5)
        db.add(batch)
        db.flush()
        for path, access in (
            ("/", "public"), ("/bad", "public"), ("/account", "public"), ("/away", "public"), ("/inside", "authenticated"),
        ):
            db.add(
                DiscoveredPage(
                    project_id=project_id, crawl_batch_id=batch.id, url=site.url + path, route_path=path, http_status=200,
                    interactive_elements={"access": access}, navigation_links=[],
                )
            )
        db.commit()
        batch_id = batch.id
    yield SimpleNamespace(id=project_id, batch_id=batch_id)
    assert client.delete(f"/api/v1/projects/{project_id}").status_code == 204


def _check(client: TestClient, project_id: int, **payload) -> dict:
    job = client.post(f"/api/v1/projects/{project_id}/jobs/seo-check", json=payload)
    assert job.status_code == 202, job.text
    assert job.json()["job_type"] == "seo_check"
    jobs_worker.execute_seo_check_job_sync(job.json()["id"])
    return client.get(f"/api/v1/jobs/{job.json()['id']}").json()


def test_check_reads_the_public_pages_and_saves_a_report(client: TestClient, site, project, signed_in_as) -> None:
    job = _check(client, project.id, crawl_batch_id=project.batch_id)
    assert job["status"] == "completed", job["error_details"]
    report = client.get(f"/api/v1/seo/reports/{job['result_reference']['seo_report_id']}").json()

    assert report["crawl_batch_id"] == project.batch_id
    assert [p["url"] for p in report["results"]["pages"]] == [f"{site.url}/", f"{site.url}/bad"]
    assert report["results"]["pages"][0]["load_ms"] > 0
    found = {p["code"]: p["pages"] for p in report["results"]["problems"]}
    assert set(found) == {
        "hidden_from_google", "broken_link", "sitemap_bad_address", "image_alt_missing", "image_large", "too_wide",
        "long_redirect",
    }
    assert found["broken_link"] == [{"url": f"{site.url}/", "detail": f"{site.url}/gone"}]
    assert found["sitemap_bad_address"][0]["url"] == f"{site.url}/old"
    assert "/big.png (600 KB)" in found["image_large"][0]["detail"]
    assert (report["high_count"], report["medium_count"], report["low_count"]) == (2, 4, 1)
    notes = " ".join(report["results"]["notes"])
    assert "2 page(s) need a login" in notes
    assert "1 page(s) did not open in time or led to another website" in notes

    # It only reads: no form is sent, no log-out link and no page behind the login is opened.
    assert {method for method, _ in site.visited} == {"GET", "HEAD"}
    assert not {"/logout", "/inside"} & {path for _, path in site.visited}

    # The list, the downloads, and who may see them.
    listed = client.get(f"/api/v1/projects/{project.id}/seo/reports").json()
    assert [r["id"] for r in listed] == [report["id"]] and "results" not in listed[0]
    pdf = client.get(f"/api/v1/seo/reports/{report['id']}/export?format=pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    book = load_workbook(io.BytesIO(client.get(f"/api/v1/seo/reports/{report['id']}/export?format=xlsx").content))
    assert book.sheetnames == ["Problems", "Pages", "Summary"]
    assert book["Problems"].max_row == 1 + sum(len(places) for places in found.values())

    stranger = signed_in_as("seo-stranger@example.com")
    for path in (f"projects/{project.id}/seo/reports", f"seo/reports/{report['id']}", f"seo/reports/{report['id']}/export"):
        assert client.get(f"/api/v1/{path}", headers=stranger).status_code == 403, path
    assert client.post(f"/api/v1/projects/{project.id}/jobs/seo-check", headers=stranger).status_code == 403
    with SessionLocal() as db:
        entry = db.query(AuditLog).filter(AuditLog.project_id == project.id, AuditLog.entity_id == job["id"]).one()
        assert entry.action == "job.enqueued"


def test_one_click_crawls_and_then_checks(client: TestClient, site, project, monkeypatch: pytest.MonkeyPatch) -> None:
    for task in (jobs_worker.crawl_website_job_task, jobs_worker.seo_check_job_task):
        monkeypatch.setattr(task, "delay", lambda *_: SimpleNamespace(id="queued"))
    crawl = client.post(
        f"/api/v1/projects/{project.id}/jobs/discover", json={"auto_limits": True, "check_seo": True, "suggest_texts": False}
    )
    assert crawl.status_code == 202, crawl.text
    result = jobs_worker.execute_crawl_job_sync(crawl.json()["id"])
    assert "generation_job_id" not in result
    queued = client.get(f"/api/v1/jobs/{result['seo_job_id']}").json()
    assert (queued["job_type"], queued["status"]) == ("seo_check", "queued")
    jobs_worker.execute_seo_check_job_sync(queued["id"])
    newest = client.get(f"/api/v1/projects/{project.id}/seo/reports").json()[0]
    assert newest["crawl_batch_id"] == result["crawl_batch_id"] != project.batch_id

    # Without the option a crawl stays a crawl.
    plain = client.post(f"/api/v1/projects/{project.id}/jobs/discover", json={"max_pages": 1}).json()
    assert "seo_job_id" not in jobs_worker.execute_crawl_job_sync(plain["id"])


def test_ai_only_adds_suggestions(site, project) -> None:
    asked: list[str] = []

    class Ai:
        def generate_json(self, system_prompt: str, user_prompt: str) -> str:
            asked.append(user_prompt)
            good = {"id": 1, "title": "=SUM(1) garden tools", "description": "Hand tools for balconies and small gardens."}
            return json.dumps({"suggestions": [good, {"id": 7, "title": "Unknown page", "description": "x" * 60}, {"id": 1}]})

    with SessionLocal() as db:
        # On a test site the texts of a hidden page are checked too, so /bad needs a title.
        row = db.get(Project, project.id)
        row.environment_type = "staging"
        db.commit()
        plain = SeoCheckService(db).run(row)
        helped = SeoCheckService(db, Ai()).run(row, suggest_texts=True)
        assert _codes(helped.results) == _codes(plain.results)
        assert [s["url"] for s in helped.results["suggestions"]] == [f"{site.url}/bad"]
        assert plain.results["suggestions"] == []
        report_id = helped.id
    assert len(asked) == 1 and "No main heading" in asked[0]

    from app.services.seo_export import export_excel, export_pdf

    with SessionLocal() as db:
        report, row = db.get(SeoReport, report_id), db.get(Project, project.id)
        cell = load_workbook(io.BytesIO(export_excel(row, report)))["AI suggestions"]["B2"]
        assert (cell.value, cell.data_type) == ("=SUM(1) garden tools", "s")
        assert export_pdf(row, report).startswith(b"%PDF")


def test_a_page_is_slow_only_if_it_is_slow_twice(site, project, monkeypatch: pytest.MonkeyPatch) -> None:
    times = {"/": [6000, 800], "/bad": [6000, 5000]}
    read = SeoCheckService._read_page

    def with_time(self, browser, url, category):
        facts, has_password = read(self, browser, url, category)
        path = url.removeprefix(site.url)
        facts.load_ms = times[path].pop(0) if path in times else facts.load_ms
        return facts, has_password

    monkeypatch.setattr(SeoCheckService, "_read_page", with_time)
    with SessionLocal() as db:
        report = SeoCheckService(db).run(db.get(Project, project.id))
        assert [p["load_ms"] for p in report.results["pages"]] == [800, 5000]
        slow = next(p for p in report.results["problems"] if p["code"] == "slow")
        assert [p["url"] for p in slow["pages"]] == [f"{site.url}/bad"]


def test_failing_ai_does_not_lose_the_check(project) -> None:
    class Ai:
        def generate_json(self, *_: str) -> str:
            return "no JSON"

    with SessionLocal() as db:
        row = db.get(Project, project.id)
        row.environment_type = "staging"
        db.commit()
        report = SeoCheckService(db, Ai()).run(row, suggest_texts=True)
        assert report.results["problems"]
        assert "AI suggestions are missing" in report.results["notes"][-1]


def test_cancelled_check_saves_nothing(client: TestClient, project) -> None:
    job = client.post(f"/api/v1/projects/{project.id}/jobs/seo-check", json={}).json()
    # Asking twice gives the same job.
    assert client.post(f"/api/v1/projects/{project.id}/jobs/seo-check", json={}).json()["id"] == job["id"]
    with SessionLocal() as db:
        assert SeoCheckService(db).run(db.get(Project, project.id), cancel_check=lambda: True) is None
        assert db.query(SeoReport).filter(SeoReport.project_id == project.id).count() == 0
    client.post(f"/api/v1/jobs/{job['id']}/cancel")
    assert jobs_worker.execute_seo_check_job_sync(job["id"]).get("skipped")


def test_clear_messages_when_there_is_nothing_to_check(client: TestClient, project) -> None:
    assert client.post(
        f"/api/v1/projects/{project.id}/jobs/seo-check", json={"crawl_batch_id": 999999999}
    ).status_code == 404
    with SessionLocal() as db:
        for page in db.query(DiscoveredPage).filter(DiscoveredPage.project_id == project.id):
            page.interactive_elements = {"access": "authenticated"}
        db.commit()
    assert "needs a login" in _check(client, project.id)["error_details"]
    with SessionLocal() as db:
        db.query(DiscoveredPage).filter(DiscoveredPage.project_id == project.id).delete()
        db.commit()
    job = _check(client, project.id)
    assert job["status"] == "failed" and "Crawl the website" in job["error_details"]
