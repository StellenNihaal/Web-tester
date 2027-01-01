"""Login, automatic sign-up, signed-in crawling and the tests generated from it, against a local website."""
import http.server
import json
import threading
from datetime import timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from app.automation import manual_login
from app.automation.auth_manager import find_project_profile
from app.automation.frontend_executor import _opens_as_visitor
from app.config import settings
from app.database.base import utc_now
from app.database.session import SessionLocal
from app.models.auth_profile import AuthProfile
from app.models.discovery import DiscoveredPage
from app.models.execution import TestResult as ResultRow
from app.models.job import BackgroundJob
from app.models.project import Project
from app.models.reporting import AuditLog
from app.models.test_case import TestCase as CaseRow
from app.security.access_control import get_current_user
from app.security.credential_vault import decrypt_credentials, encrypt_credentials
from app.services import live_view
from app.services.auth_preparation import AuthPreparationService
from app.services.failure_explanation import explain_failure
from app.services.failure_triage import by_rules
from app.services.test_generator import GeminiAPIError, GeminiClient, _looks_destructive, _session_for
from app.services.test_validator import TestValidationError, validate_frontend_generation
from app.workers import jobs_worker

INBOX = "inbox@qa-team.example.com"

_SIGNUP_FORM = """
<form method="post" action="/signup">
  <label>Full name <input name="name" required></label>
  <label>Work email <input type="email" name="email" required></label>
  <label>Phone (optional) <input type="tel" name="phone"></label>
  <label>Password <input type="password" name="password" required minlength="8"></label>
  <label>Repeat password <input type="password" name="confirm_password" required></label>
  <select name="plan" required><option value="">Choose</option><option value="basic">Basic</option></select>
  <div style="position:absolute;left:-5000px"><input name="website" tabindex="-1"></div>
  <label><input type="checkbox" name="terms" required> I agree to the terms</label>
  <label><input type="checkbox" name="news"> Send me the newsletter</label>
  %s
  <button type="submit">Create account</button>
</form>"""
_LOGIN_FORM = """
<form method="post" action="/login">
  <input type="email" name="email" required><input type="password" name="password" required>
  <button type="submit">Log in</button>
</form>"""
# Signs in without loading a page, like most single-page apps.
_SPA_LOGIN = """
<div id="app"></div>
<script>
const app = document.getElementById('app');
app.innerHTML = `<form><input type="email" name="email"><input type="password" name="password">
  <button type="submit">Log in</button><p role="alert"></p></form>`;
app.querySelector('form').onsubmit = async (e) => {
  e.preventDefault();
  const answer = await fetch('/login', {method: 'POST', body: new URLSearchParams(new FormData(e.target))});
  if (answer.url.endsWith('/dashboard')) { history.pushState({}, '', '/dashboard'); app.innerHTML = '<h1>Dashboard</h1>'; }
  else app.querySelector('[role=alert]').textContent = 'Wrong email or password for ' + e.target.email.value;
};
</script>"""
# Like many Laravel sites: no email field, and other forms with a submit button around it.
_PLAIN_LOGIN = """
<form action="/about"><input type="search" name="q"><input name="search_for"><button type="submit">Search</button></form>
<form method="post" action="/login"><input type="hidden" name="_token" value="x">
  <input type="text" name="login" placeholder="Username or Email"><input type="password" name="password">
  <button type="button">Show</button><input type="checkbox" name="remember"><button type="submit">Sign In</button></form>
<button type="submit">Login With Office 365</button>"""
# The form is there before its code: until then a submit reloads the page with the typed values in the address.
_LATE_LOGIN = """
<div id="%s"><form><input type="email" name="email"><input type="password" name="password">
  <button type="submit">Log in</button></form></div>
<script>setTimeout(() => {
  const form = document.querySelector('form');
  form.__reactProps$test = {};
  form.onsubmit = async (e) => {
    e.preventDefault();
    await fetch('/login', {method: 'POST', body: new URLSearchParams(new FormData(form))});
    location.href = '/dashboard';
  };
}, 1500);</script>"""


class Site:
    """A website with public pages, sign-up, login and pages for signed-in users."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.accounts: dict[str, str] = {}
        self.signups: list[dict[str, str]] = []
        self.logins = 0
        self.logouts = 0
        self.deletes = 0
        self.has_signup = True
        self.has_login = True
        self.spa_login = False
        self.plain_login = False
        self.late_login: str | None = None  # id of the element around the form
        self.login_queries: list[str] = []
        self.captcha = False
        self.one_time_code = False
        self.has_help = False
        self.refuse_signup = False
        self.verify_email = False
        self.confirmed = True


@pytest.fixture(scope="module")
def _server():
    site = Site()

    class Handler(http.server.BaseHTTPRequestHandler):
        def _html(self, body: str, status: int = 200, title: str = "Shop") -> None:
            self.send_response(status)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(f"<html><head><title>{title}</title></head><body>{body}</body></html>".encode())

        def _redirect(self, to: str, cookie: str | None = None) -> None:
            self.send_response(303)
            self.send_header("Location", to)
            if cookie:
                self.send_header("Set-Cookie", cookie)
            self.end_headers()

        @property
        def _user(self) -> bool:
            return "session=ok" in (self.headers.get("Cookie") or "")

        def do_GET(self) -> None:
            path = urlsplit(self.path).path
            if path == "/":
                nav = "<a href='/about'>About</a>"
                nav += "<a href='/login'>Log in</a>" if site.has_login else ""
                nav += "<a href='/signup'>Sign up</a>" if site.has_signup else ""
                self._html(nav, title="Home")
            elif path == "/about":
                self._html("<h1>About</h1>", title="About")
            elif path == "/signup" and site.has_signup:
                self._html(_SIGNUP_FORM % ('<div class="g-recaptcha">x</div>' if site.captcha else ""), title="Sign up")
            elif path == "/login" and site.has_login:
                site.login_queries.append(urlsplit(self.path).query)
                form = _LATE_LOGIN % site.late_login if site.late_login else _LOGIN_FORM
                form = _PLAIN_LOGIN if site.plain_login else form
                form += "<input autocomplete='one-time-code'>" if site.one_time_code else ""
                self._html(_SPA_LOGIN if site.spa_login else form, title="Log in")
            elif path == "/help" and site.has_help:
                self._html("<h1>Help</h1>", title="Help")
            elif path == "/forgot":  # only for visitors
                self._redirect("/dashboard") if self._user else self._html("<a href='/broken'>Use Google</a>", title="Forgot")
            elif path == "/broken":
                self._html("<h1>Server Error</h1>", 500)
            elif path == "/check":
                self._html("<h1>Check your email</h1><p>We sent a confirmation link.</p>")
            elif path in ("/dashboard", "/orders"):
                if not self._user:
                    self._redirect("/login")
                elif path == "/dashboard":
                    self._html(
                        "<h1>Dashboard</h1><a href='/orders'>Orders</a><a href='/logout'>Log out</a>"
                        "<a href='/orders/delete/1'>Delete</a>" + ("<a href='/help'>Help</a>" if site.has_help else ""),
                        title="Dashboard",
                    )
                else:
                    self._html("<form><input name='item' required><button>Add order</button></form>", title="Orders")
            elif path == "/logout":
                site.logouts += 1
                self._redirect("/", "session=; Max-Age=0; Path=/")
            elif path.startswith("/orders/delete"):
                site.deletes += 1
                self._redirect("/orders")
            else:
                self._html("Not found", 404)

        def do_POST(self) -> None:
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
            form = {k: v[0] for k, v in parse_qs(raw, keep_blank_values=True).items()}
            if self.path == "/signup":
                site.signups.append(form)
                if form["email"] in site.accounts:
                    self._html("<p role='alert'>That email is already registered</p>" + _SIGNUP_FORM % "", 400)
                elif site.refuse_signup:
                    self._html("<p role='alert'>We cannot accept this address</p>" + _SIGNUP_FORM % "", 400)
                else:
                    site.accounts[form["email"]] = form["password"]
                    self._redirect("/check" if site.verify_email else "/login")
            elif self.path == "/login":
                site.logins += 1
                if site.accounts.get(form.get("email") or form.get("login")) != form["password"]:
                    if site.plain_login:
                        note = "<p class='text-sm text-red-500'>These credentials do not match our records.</p>"
                        self._html(note + "<label style='color:red'>Required field</label>" + _PLAIN_LOGIN)
                    else:
                        self._html("<p role='alert'>Wrong email or password</p>" + _LOGIN_FORM)
                elif not site.confirmed:
                    self._redirect("/check")
                else:
                    self._redirect("/dashboard", "session=ok; Path=/")

        def log_message(self, format, *args) -> None:
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield site, f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def site(_server, monkeypatch: pytest.MonkeyPatch) -> Site:
    monkeypatch.setattr(settings, "ALLOW_LOCAL_TARGETS", True)
    _server[0].reset()
    _server[0].url = _server[1]
    return _server[0]


@pytest.fixture
def db(require_test_database):
    session = SessionLocal()
    yield session
    session.close()


@pytest.fixture
def project_id(client: TestClient, site: Site):
    response = client.post(
        "/api/v1/projects",
        json={"name": "Auth workflow", "base_url": site.url, "allowed_domains": ["127.0.0.1"], "signup_email": INBOX},
    )
    assert response.status_code == 201, response.text
    assert response.json()["signup_email"] == INBOX
    pid = response.json()["id"]
    yield pid
    assert client.delete(f"/api/v1/projects/{pid}").status_code == 204


def _prepare(db, project_id: int, **options):
    return AuthPreparationService(db, allow_local=True, timeout_ms=5000).prepare(db.get(Project, project_id), **options)


def _add_login(db, project_id: int, url: str, password: str = "Right#Pass1") -> AuthProfile:
    profile = AuthProfile(
        project_id=project_id,
        name="Given login",
        module_type="frontend",
        auth_type="form_login",
        login_url=f"{url}/login",
        encrypted_credentials=encrypt_credentials({"username": "user@example.com", "password": password}),
    )
    db.add(profile)
    db.commit()
    return profile


def test_signs_up_once_with_mandatory_fields_and_reuses_the_account(db, site: Site, project_id: int) -> None:
    first = _prepare(db, project_id)
    assert first.status == "signed_up", first.message
    assert first.landing_url == f"{site.url}/dashboard"

    (sent,) = site.signups
    assert sent["email"] == INBOX and sent["name"] and sent["plan"] == "basic" and sent["terms"] == "on"
    assert sent["password"] == sent["confirm_password"]
    assert sent["phone"] == "" and sent["website"] == "" and "news" not in sent  # optional, trap, advertising

    profile = db.get(AuthProfile, first.auth_profile_id)
    assert sent["password"] not in profile.encrypted_credentials and sent["password"] not in first.message
    audit = db.query(AuditLog).filter(AuditLog.project_id == project_id, AuditLog.action == "auth_profile.auto_signup")
    assert audit.count() == 1 and INBOX not in json.dumps(audit.one().metadata_json)

    logins = site.logins
    again = _prepare(db, project_id)
    assert again.status == "signed_in" and again.auth_profile_id == first.auth_profile_id
    assert len(site.signups) == 1 and site.logins == logins  # the saved session still works


def test_given_login_is_used_instead_of_signing_up(db, site: Site, project_id: int) -> None:
    site.accounts["user@example.com"] = "Right#Pass1"
    _add_login(db, project_id, site.url)
    outcome = _prepare(db, project_id)
    assert outcome.status == "signed_in" and site.signups == []


def test_login_form_that_the_saved_selectors_do_not_fit(db, site: Site, project_id: int) -> None:
    site.plain_login = True
    site.accounts["shop-user"] = "Right#Pass1"
    profile = _add_login(db, project_id, site.url)
    # What the dashboard saves unless the user changes it.
    profile.encrypted_credentials = encrypt_credentials(
        {
            "username": "shop-user",
            "password": "Right#Pass1",
            "username_selector": 'input[name="email"], input[type="email"]',
            "password_selector": 'input[type="password"]',
            "submit_selector": 'button[type="submit"]',
        }
    )
    db.commit()
    outcome = _prepare(db, project_id)
    assert outcome.status == "signed_in", outcome.message
    assert site.logins == 1


def test_reason_for_a_refused_login_is_read_from_plain_red_text(db, site: Site, project_id: int) -> None:
    site.plain_login = True
    _add_login(db, project_id, site.url)
    outcome = _prepare(db, project_id)
    assert outcome.status == "login_failed"
    assert "The site refused the login: These credentials do not match our records." in outcome.message
    assert "Required field" not in outcome.message
    assert site.logins == 1


@pytest.mark.parametrize("wrapper", ["__next", "unknown-framework"])
def test_login_form_that_is_visible_before_it_works(db, site: Site, project_id: int, wrapper: str) -> None:
    site.late_login = wrapper
    site.accounts["user@example.com"] = "Right#Pass1"
    _add_login(db, project_id, site.url)
    outcome = _prepare(db, project_id)
    assert outcome.status == "signed_in", outcome.message
    assert outcome.landing_url == f"{site.url}/dashboard"
    assert site.logins == 1
    assert not any(site.login_queries)  # the password never reached the server in an address


def test_single_page_app_login_is_recognised(db, site: Site, project_id: int) -> None:
    site.spa_login = True
    site.accounts["user@example.com"] = "Right#Pass1"
    profile = _add_login(db, project_id, site.url)
    assert _prepare(db, project_id).status == "signed_in"

    profile.encrypted_credentials = encrypt_credentials({"username": "user@example.com", "password": "Wrong#Pass1"})
    profile.storage_state_path = None
    db.commit()
    refused = _prepare(db, project_id)
    assert refused.status == "login_failed" and "Wrong email or password" in refused.message
    assert "user@example.com" not in refused.message and "Wrong#Pass1" not in refused.message
    assert site.signups == []  # a failed login never leads to a second account


def test_why_no_account_is_created(db, site: Site, project_id: int) -> None:
    project = db.get(Project, project_id)
    project.environment_type = "production"
    db.commit()
    assert _prepare(db, project_id).status == "skipped"
    project.signup_email = None
    db.commit()
    assert "test inbox" in _prepare(db, project_id, confirm_production_signup=True).message
    site.has_signup = False
    assert _prepare(db, project_id).status == "not_available"
    site.has_login = False
    assert _prepare(db, project_id).message == "No login or sign-up page was found."
    assert site.signups == [] and find_project_profile(db, project_id) is None


def test_production_signup_runs_when_confirmed(db, site: Site, project_id: int) -> None:
    db.get(Project, project_id).environment_type = "production"
    db.commit()
    assert _prepare(db, project_id, confirm_production_signup=True).status == "signed_up"


@pytest.mark.parametrize(
    ("setup", "expected", "attempts"),
    [
        ({"captcha": True}, "CAPTCHA", 0),
        ({"refuse_signup": True}, "We cannot accept this address", 2),
        ({"accounts": {INBOX: "other"}}, "already has an account", 1),
    ],
)
def test_refused_signup_is_reported_and_leaves_no_login(
    db, site: Site, project_id: int, setup: dict, expected: str, attempts: int
) -> None:
    for name, value in setup.items():
        setattr(site, name, value)
    outcome = _prepare(db, project_id)
    assert outcome.status == "signup_failed" and expected in outcome.message
    assert len(site.signups) == attempts and find_project_profile(db, project_id) is None


def test_email_confirmation_is_left_to_a_person(db, site: Site, project_id: int) -> None:
    site.verify_email, site.confirmed = True, False
    assert _prepare(db, project_id).status == "verification_required"
    assert _prepare(db, project_id).status == "verification_required"
    assert len(site.signups) == 1
    site.confirmed = True  # the user opened the email
    assert _prepare(db, project_id).status == "signed_in"
    assert len(site.signups) == 1


def _enqueue_and_crawl(client: TestClient, project_id: int, monkeypatch, **options) -> dict:
    monkeypatch.setattr("app.api.jobs.crawl_website_job_task.delay", lambda *_: SimpleNamespace(id="crawl"))
    monkeypatch.setattr(jobs_worker.generate_frontend_tests_job_task, "delay", lambda *_: SimpleNamespace(id="gen"))
    job = client.post(
        f"/api/v1/projects/{project_id}/jobs/discover",
        json={"max_pages": 20, "timeout_ms": 5000, **options},
    )
    assert job.status_code == 202, job.text
    return jobs_worker.execute_crawl_job_sync(job.json()["id"])


def test_crawl_generate_and_run_as_a_signed_in_user(
    client: TestClient, db, site: Site, project_id: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _enqueue_and_crawl(client, project_id, monkeypatch, auth_mode="auto", generate_tests=True)
    assert result["authentication"]["status"] == "signed_up", result
    assert result["authentication"]["signed_in_pages"] == 2

    pages = {p.route_path: p for p in db.query(DiscoveredPage).filter(DiscoveredPage.project_id == project_id)}
    access = {route: page.interactive_elements["access"] for route, page in pages.items()}
    assert access == {
        "/": "public",
        "/about": "public",
        "/login": "public",
        "/signup": "public",
        "/dashboard": "authenticated",
        "/orders": "authenticated",
    }
    assert site.logouts == 0 and site.deletes == 0

    # The AI answers for the form pages only, so the other pages need the built-in tests.
    prompts: list[str] = []

    def fake_ai(self, system_prompt: str, user_prompt: str) -> str:
        prompts.append(user_prompt)
        return json.dumps(
            {
                "test_cases": [
                    {
                        "test_case_id": "FE-001",
                        "title": "Login page is shown",
                        "description": "Only opens the page",
                        "category": "navigation",
                        "priority": "P2",
                        "severity": "low",
                        "target_route": "/login",
                        "steps": [{"action": "navigate", "url": "/login"}, {"action": "assert_visible", "selector": "form"}],
                        "expected_result": "Shown",
                    },
                    {
                        "test_case_id": "FE-002",
                        "title": "Order without an item is refused",
                        "description": "Submits the empty order form",
                        "category": "form_validation",
                        "priority": "P1",
                        "severity": "high",
                        "target_route": "/orders",
                        "steps": [
                            {"action": "navigate", "url": "/orders"},
                            {"action": "click", "selector": "form button"},
                            {"action": "assert_url", "url": "/orders"},
                        ],
                        "expected_result": "The page stays open",
                    },
                ]
            }
        )

    monkeypatch.setattr(GeminiClient, "generate_json", fake_ai)
    generated = jobs_worker.execute_generate_frontend_job_sync(result["generation_job_id"])
    assert generated.get("status") != "failed", generated
    password = decrypt_credentials(find_project_profile(db, project_id).encrypted_credentials)["password"]
    assert all(password not in p and INBOX not in p for p in prompts)

    db.rollback()
    cases = db.query(CaseRow).filter(CaseRow.project_id == project_id).all()
    assert all(c.approval_status == "approved" for c in cases)
    assert {c.target_identifier for c in cases} == set(pages)
    assert not any("Login page is shown" in c.title for c in cases)
    sessions = {c.target_identifier: c.structured_definition["session"] for c in cases}
    assert sessions["/orders"] == sessions["/dashboard"] == "authenticated"
    assert sessions["/login"] == sessions["/signup"] == sessions["/"] == "anonymous"

    ids = [c.id for c in cases]
    monkeypatch.setattr("app.api.jobs.run_frontend_tests_job_task.delay", lambda *_: SimpleNamespace(id="run"))
    rejected = client.post(f"/api/v1/test-cases/{ids[0]}/reject", json={})
    assert rejected.status_code == 200, rejected.text
    refused = client.post(f"/api/v1/projects/{project_id}/jobs/run-frontend", json={"test_case_ids": ids})
    assert refused.status_code >= 400  # a rejected test never runs
    approved = client.post(f"/api/v1/projects/{project_id}/test-cases/batch-approve", json={"test_case_ids": ids})
    assert approved.status_code == 200, approved.text
    run = client.post(f"/api/v1/projects/{project_id}/jobs/run-frontend", json={"test_case_ids": ids})
    assert run.status_code == 202, run.text
    run_id = run.json()["result_reference"]["run_id"]
    filmed: list[tuple[int, str]] = []
    done, announced, ended = live_view.Film.done, [], []
    monkeypatch.setattr(live_view, "announce", lambda test_case_id, title, steps: announced.append(test_case_id))
    finish = live_view.Film.finish
    monkeypatch.setattr(live_view.Film, "finish", lambda film: (ended.append(film.status["test_case_id"]), finish(film)))
    monkeypatch.setattr(live_view.Film, "done", lambda film, number, status: (filmed.append((film.job_id, status)), done(film, number, status)))
    jobs_worker.execute_run_job_sync(run.json()["id"], run_id, ids, module_type="frontend", allow_local=True)
    assert filmed and set(filmed) == {(run.json()["id"], "passed")}  # somebody could have watched every step
    assert announced == ended and sorted(announced) == sorted(ids)  # one after the other, each from begin to end

    db.rollback()
    results = db.query(ResultRow).filter(ResultRow.test_run_id == run_id).all()
    titles = {c.id: c.title for c in cases}
    assert {titles[r.test_case_id]: r.status for r in results} == {t: "passed" for t in titles.values()}
    assert len(site.accounts) == 1  # the sign-up test was submitted and created no second account
    assert site.signups[-1]["email"] == INBOX and site.signups[-1]["name"]

    # A login that a run has used can still be deleted.
    profile_id = result["authentication"]["auth_profile_id"]
    assert client.delete(f"/api/v1/projects/{project_id}/auth-profiles/{profile_id}").status_code == 204


def test_pages_behind_the_login_are_crawled_first(db, site: Site, project_id: int, monkeypatch) -> None:
    from app.services.route_discovery import CrawlConfig, RouteDiscoveryService, _area_of

    assert _area_of("https://a.example/dashboard/billing") == "https://a.example/dashboard/"
    assert _area_of("https://a.example/") is None

    visited: list[str] = []
    links = {"/app": ["/help", "/blog", "/app/orders", "/apple"], "/app/orders": ["/app/orders/new"]}

    def crawl_page(self, *, context, norm_current, depth, **_):
        path = urlsplit(norm_current).path
        visited.append(path)
        entry = SimpleNamespace(final_url=norm_current, interactive_elements={})
        return entry, [site.url + to for to in links.get(path, [])], context

    monkeypatch.setattr(RouteDiscoveryService, "_crawl_single_page", crawl_page)
    RouteDiscoveryService(db)._crawl(
        db.get(Project, project_id),
        [f"{site.url}/app"],
        CrawlConfig(max_concurrent_pages=1, allow_local=True),
        [],
        None,
        None,
        first=_area_of(f"{site.url}/app"),
    )
    assert visited == ["/app", "/app/orders", "/app/orders/new", "/help", "/blog", "/apple"]


def test_only_pages_that_need_the_login_are_marked(
    client: TestClient, db, site: Site, project_id: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    site.has_help = True  # only the dashboard links to it, but anyone can open it
    site.accounts["user@example.com"] = "Right#Pass1"
    _add_login(db, project_id, site.url)
    result = _enqueue_and_crawl(client, project_id, monkeypatch, auth_mode="auto")
    assert result["authentication"]["signed_in_pages"] == 2, result
    pages = db.query(DiscoveredPage).filter(DiscoveredPage.project_id == project_id).all()
    needs_login = {p.route_path for p in pages if p.interactive_elements["access"] == "authenticated"}
    assert needs_login == {"/dashboard", "/orders"}
    assert "/help" in {p.route_path for p in pages}


@pytest.mark.parametrize("finishes", [True, False])
def test_login_by_hand_where_a_code_is_asked(
    client: TestClient, db, site: Site, project_id: int, monkeypatch: pytest.MonkeyPatch, finishes: bool
) -> None:
    site.one_time_code = True
    site.accounts["user@example.com"] = "Right#Pass1"
    profile = _add_login(db, project_id, site.url)
    blocked = _prepare(db, project_id)
    assert blocked.status == "login_failed" and "Open Live Browser" in blocked.message
    assert site.logins == 0  # the program itself does not try

    steps = {"n": 0}

    def person(page) -> None:
        steps["n"] += 1
        if steps["n"] == 2 and finishes:
            assert page.locator("[name=email]").input_value() == "user@example.com"  # typed for the person
            page.locator("button").click()
            page.wait_for_url("**/dashboard")
        elif steps["n"] == 5:
            page.close()
        else:
            page.wait_for_timeout(50)

    monkeypatch.setattr(manual_login, "_HEADLESS", True)
    monkeypatch.setattr(manual_login, "_pause", person)
    path = f"/api/v1/projects/{project_id}/auth-profiles/{profile.id}"
    answer = client.post(f"{path}/manual-login")
    assert answer.status_code == 200, answer.text
    assert answer.json()["success"] is finishes, answer.text
    assert "Right#Pass1" not in answer.text

    db.rollback()
    outcome = _prepare(db, project_id)
    assert outcome.status == ("signed_in" if finishes else "login_failed"), outcome.message
    assert site.logins == (1 if finishes else 0)
    assert client.post(f"{path}/test", json={}).json()["success"] is finishes


def test_login_by_hand_is_for_local_use_and_keeps_only_the_tested_site(
    client: TestClient, db, site: Site, project_id: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = SimpleNamespace(allowed_domains=["app.shop.example"])
    cookies = [{"domain": ".shop.example"}, {"domain": "api.shop.example"}, {"domain": ".google.com"}]
    kept = manual_login._own_session({"cookies": cookies, "origins": [{"origin": "https://accounts.google.com"}]}, project)
    assert kept == {"cookies": cookies[:2], "origins": []}

    profile = _add_login(db, project_id, site.url)
    monkeypatch.setattr("app.api.authentication.settings.APP_ENV", "production")
    monkeypatch.setattr("app.api.authentication.log_in_by_hand", lambda *a, **k: pytest.fail("opened a window"))
    client.app.dependency_overrides[get_current_user] = lambda: db.get(Project, project_id).owner
    try:
        path = f"/api/v1/projects/{project_id}/auth-profiles/{profile.id}/manual-login"
        assert client.post(path).status_code == 409
    finally:
        client.app.dependency_overrides.pop(get_current_user)
        monkeypatch.undo()


def test_failed_login_still_crawls_public_pages(
    client: TestClient, db, site: Site, project_id: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    _add_login(db, project_id, site.url, password="Wrong#Pass1")
    result = _enqueue_and_crawl(client, project_id, monkeypatch, auth_mode="auto")
    assert result["authentication"]["status"] == "login_failed"
    assert result["pages_discovered"] == 4 and "generation_job_id" not in result
    job = db.query(BackgroundJob).filter(BackgroundJob.project_id == project_id).one()
    assert job.status == "completed" and "public pages only" in job.current_step


def test_crawl_without_auth_mode_never_signs_up(
    client: TestClient, site: Site, project_id: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _enqueue_and_crawl(client, project_id, monkeypatch)
    assert "authentication" not in result and site.signups == [] and site.logins == 0


def test_basic_tests_are_saved_when_the_ai_takes_too_long(
    client: TestClient, db, site: Site, project_id: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enqueue_and_crawl(client, project_id, monkeypatch, auth_mode="auto")
    asked: list[str] = []
    monkeypatch.setattr(GeminiClient, "generate_json", lambda self, system, user: asked.append(user))
    monkeypatch.setattr("app.services.test_generator._AI_TIME_BUDGET_S", -1)
    monkeypatch.setattr("app.api.jobs.generate_frontend_tests_job_task.delay", lambda *_: SimpleNamespace(id="gen"))
    job = client.post(f"/api/v1/projects/{project_id}/jobs/generate-frontend", json={"cover_all_pages": True})
    result = jobs_worker.execute_generate_frontend_job_sync(job.json()["id"])
    assert asked == [] and result["generated_count"] == 6 and "AI was unavailable" in result["note"]


def test_built_in_tests_are_saved_when_the_ai_is_down(
    client: TestClient, db, site: Site, project_id: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enqueue_and_crawl(client, project_id, monkeypatch, auth_mode="auto")

    def down(self, system_prompt: str, user_prompt: str) -> str:
        raise GeminiAPIError(503, "high demand")

    monkeypatch.setattr(GeminiClient, "generate_json", down)
    monkeypatch.setattr("app.api.jobs.generate_frontend_tests_job_task.delay", lambda *_: SimpleNamespace(id="gen"))
    job = client.post(f"/api/v1/projects/{project_id}/jobs/generate-frontend", json={"cover_all_pages": True})
    result = jobs_worker.execute_generate_frontend_job_sync(job.json()["id"])
    assert result["generated_count"] == 6 and "AI was unavailable" in result["note"]


@pytest.fixture
def one_group_per_page(
    client: TestClient, site: Site, project_id: int, monkeypatch: pytest.MonkeyPatch
) -> int:
    """A waiting job that generates tests for every page, with one AI request per page. Returns its id."""
    _enqueue_and_crawl(client, project_id, monkeypatch, auth_mode="auto")
    monkeypatch.setattr("app.services.test_generator._group_pages", lambda pages: [[p] for p in pages])
    monkeypatch.setattr("app.api.jobs.generate_frontend_tests_job_task.delay", lambda *_: SimpleNamespace(id="gen"))
    job = client.post(f"/api/v1/projects/{project_id}/jobs/generate-frontend", json={"cover_all_pages": True})
    return job.json()["id"]


def test_an_unusable_ai_answer_does_not_stop_the_other_pages(
    one_group_per_page: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []
    monkeypatch.setattr(GeminiClient, "generate_json", lambda self, system, user: asked.append(user) or "{}")
    note = jobs_worker.execute_generate_frontend_job_sync(one_group_per_page)["note"]
    assert len(asked) > 2 and f"unavailable for {len(asked)} of {len(asked)}" in note
    assert note.endswith("Reason: Some answers of the AI could not be used")


def test_the_ai_is_asked_only_once_after_its_daily_limit(
    one_group_per_page: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    quota = (
        "You exceeded your current quota. * Quota exceeded for metric: free_tier_requests, limit: 20, "
        "description: Generate content requests per day limit exceeded. Please retry in 3h1m13.3s."
    )
    posts: list[str] = []

    def refuse(self, url: str, **_: object) -> httpx.Response:
        posts.append(url)
        return httpx.Response(429, json={"error": {"message": quota}}, request=httpx.Request("POST", url))

    monkeypatch.setattr(settings, "GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(settings, "RAG_ENABLED", False)
    monkeypatch.setattr(httpx.Client, "post", refuse)
    result = jobs_worker.execute_generate_frontend_job_sync(one_group_per_page)
    assert len(posts) == 1 and result["generated_count"] == 6
    assert result["note"].endswith("The daily Gemini limit of 20 requests is used up and resets in about 3 hour(s)")


def test_signed_in_test_is_blocked_without_a_login(
    client: TestClient, db, site: Site, project_id: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = CaseRow(
        project_id=project_id,
        module_type="frontend",
        title="Orders",
        description="Opens orders",
        category="navigation",
        severity="low",
        target_identifier="/orders",
        structured_definition={
            "start_url": "/orders",
            "session": "authenticated",
            "steps": [{"action": "navigate", "url": "/orders"}, {"action": "assert_url", "url": "/orders"}],
        },
        expected_result="Opens",
    )
    db.add(case)
    db.commit()
    client.post(f"/api/v1/projects/{project_id}/test-cases/batch-approve", json={"test_case_ids": [case.id]})
    run = client.post(
        f"/api/v1/projects/{project_id}/frontend/runs", json={"test_case_ids": [case.id], "async_mode": False}
    )
    db.rollback()
    row = db.query(ResultRow).filter(ResultRow.test_run_id == run.json()["id"]).one()
    assert row.status == "error" and "no login that works" in f"{row.error_description} {row.actual_result}"


def _case(route: str, steps: list[dict], **extra):
    page = DiscoveredPage(
        url=f"https://example.com{route}",
        route_path=route,
        interactive_elements={"access": "public", "forms": [{"fields": [{"type": "password", "name": "p"}]}]},
    )
    payload = {
        "test_cases": [
            {
                "test_case_id": "FE-001",
                "title": "Case",
                "description": "Some case",
                "category": "authentication",
                "priority": "P1",
                "severity": "high",
                "target_route": route,
                "steps": steps,
                "expected_result": "Works",
                **extra,
            }
        ]
    }
    return page, payload


def test_validator_drops_tests_that_only_open_an_auth_page() -> None:
    page, payload = _case("/login", [{"action": "navigate", "url": "/login"}, {"action": "assert_visible", "selector": "form"}])
    with pytest.raises(TestValidationError, match="without submitting the form"):
        validate_frontend_generation(payload, [page])


def test_session_and_destructive_flags_do_not_rely_on_the_ai() -> None:
    page, payload = _case(
        "/login",
        [
            {"action": "fill", "selector": "#p", "value": "{{AUTH_PASSWORD}}"},
            {"action": "click", "selector": "button"},
            {"action": "assert_url", "url": "/login"},
        ],
        session="authenticated",
    )
    (case,) = validate_frontend_generation(payload, [page])
    assert _session_for(case, [page]) == "anonymous"
    assert _looks_destructive(case, "anonymous") is False

    page, payload = _case("/login", [{"action": "click", "selector": "#delete-account"}, {"action": "assert_url", "url": "/"}])
    (case,) = validate_frontend_generation(payload, [page])
    assert _looks_destructive(case, "authenticated") is True


def test_old_tests_of_visitor_pages_open_without_the_login_and_a_server_error_is_a_bug(
    client: TestClient, db, site: Site, project_id: int
) -> None:
    """The pages were found and their tests written before the project had a login."""
    for route in ("/forgot", "/broken"):
        db.add(DiscoveredPage(project_id=project_id, url=site.url + route, route_path=route, interactive_elements={}, navigation_links=[]))
    db.commit()
    site.accounts["user@example.com"] = "Right#Pass1"
    _add_login(db, project_id, site.url)

    def add(route: str, *steps: dict, **extra) -> int:
        row = CaseRow(
            project_id=project_id, module_type="frontend", title=f"Page opens: {route}", description="x", category="navigation", severity="low",
            target_identifier=route, expected_result="Opens", approval_status="approved", approved_at=utc_now(),
            structured_definition={"start_url": route, "steps": [{"action": "navigate", "url": route}, *steps], **extra},
        )
        db.add(row)
        db.commit()
        return row.id

    forgot = add("/forgot", {"action": "assert_title", "expected_text": "Forgot"}, {"action": "assert_url", "url": "/forgot"})
    inside = add("/dashboard", {"action": "assert_url", "url": "/dashboard"}, session="authenticated")
    broken = add("/broken", {"action": "assert_url", "url": "/broken"})
    link = add("/forgot", {"action": "click", "selector": "a"}, {"action": "assert_url", "url": "/broken"}, session="anonymous")
    run = client.post(
        f"/api/v1/projects/{project_id}/frontend/runs", json={"test_case_ids": [forgot, inside, broken, link], "async_mode": False}
    )
    assert run.status_code in (200, 201, 202), run.text
    db.rollback()
    rows = {r.test_case_id: r for r in db.query(ResultRow).filter(ResultRow.test_run_id == run.json()["id"])}
    assert {i: r.status for i, r in rows.items()} == {forgot: "passed", inside: "passed", broken: "failed", link: "failed"}
    for row in (rows[broken], rows[link]):
        assert row.response_snapshot["error_code"] == "server_error"
        assert row.bug_report.confirmation == "The website's server answered with an error (500)."
        assert by_rules(row, None) == ("app", "The website's server answers with an error (500)")
        assert "internal error (HTTP 500)" in explain_failure(row, db.get(CaseRow, row.test_case_id))


def test_a_page_and_a_login_saved_at_the_same_moment(db, site: Site, project_id: int) -> None:
    """The clock of Windows moves in steps, so the page before the login can have the same time."""
    page = DiscoveredPage(project_id=project_id, url=site.url + "/forgot", route_path="/forgot", interactive_elements={}, navigation_links=[])
    db.add(page)
    db.commit()
    login = _add_login(db, project_id, site.url)
    old_test = CaseRow(project_id=project_id, target_identifier="/forgot", structured_definition={})
    for later, as_visitor in ((0, True), (1, False)):
        page.discovered_at = login.created_at + timedelta(seconds=later)
        db.commit()
        assert _opens_as_visitor(db, old_test, login) is as_visitor


def test_built_in_tests_are_not_written_twice(
    client: TestClient, db, site: Site, project_id: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enqueue_and_crawl(client, project_id, monkeypatch, auth_mode="auto")
    monkeypatch.setattr("app.services.test_generator._AI_TIME_BUDGET_S", -1)
    monkeypatch.setattr("app.api.jobs.generate_frontend_tests_job_task.delay", lambda *_: SimpleNamespace(id="gen"))
    made = []
    for _ in range(2):
        job = client.post(f"/api/v1/projects/{project_id}/jobs/generate-frontend", json={"cover_all_pages": True})
        made.append(sorted(jobs_worker.execute_generate_frontend_job_sync(job.json()["id"])["test_case_ids"]))
    db.rollback()
    assert made[0] == made[1] and db.query(CaseRow).filter(CaseRow.project_id == project_id).count() == len(made[0]) == 6
