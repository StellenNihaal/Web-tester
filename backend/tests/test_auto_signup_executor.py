import http.server
import json
import socketserver
import threading
from datetime import timedelta

import pytest

from app.automation.browser_engine import BrowserManager
from app.database.base import utc_now
from app.models.project import Project
from app.schemas.auto_signup import AutoSignupBatchApproval, AutoSignupScenario, SignupFieldSchema, SignupFormSchema
from app.services.auto_signup_data_generator import AutoSignupDataGenerator
from app.services.auto_signup_executor import AutoSignupAuthorizationError, AutoSignupExecutor
from app.services.auto_signup_scenario_generator import AutoSignupScenarioGenerator
from app.services.website_analyzer import discover_signup_form


def _make_project(base_url: str, *, env: str = "staging", allowed_domains: list[str] | None = None) -> Project:
    return Project(
        id=101,
        owner_id=1,
        name="Auto Signup Test Project",
        base_url=base_url,
        allowed_domains=allowed_domains or ["127.0.0.1"],
        environment_type=env,
    )


def _make_approval(
    *,
    project_id: int = 101,
    target_domain: str = "127.0.0.1",
    env: str = "staging",
    expires_delta: timedelta | None = timedelta(hours=1),
    approved_scenario_ids: list[str] | None = None,
    authorized_tenants: list[str] | None = None,
) -> AutoSignupBatchApproval:
    now = utc_now()
    return AutoSignupBatchApproval(
        batch_id="batch-chunk5-001",
        project_id=project_id,
        requested_by_user_id=1,
        target_domain=target_domain,
        authorized_tenant_subdomains=authorized_tenants or [],
        approved_at=now,
        expires_at=(now + expires_delta) if expires_delta is not None else None,
        approved_scenario_ids=approved_scenario_ids if approved_scenario_ids is not None else ["SC-POS-01"],
        environment_type=env,
    )


def test_auto_signup_authorization_safeguards() -> None:
    """Covers 12, 14: unauthorized domain, production env, missing/expired/mismatched approval."""
    proj = _make_project("https://acme.example.test", allowed_domains=["example.test"])
    sc = AutoSignupScenario(
        scenario_id="SC-POS-01",
        category="positive",
        description="Valid signup",
        expected_outcome="Success",
    )
    executor = AutoSignupExecutor()

    # 14a. Missing approval
    with pytest.raises(AutoSignupAuthorizationError):
        executor.verify_authorization(proj, "https://acme.example.test/signup", sc, None)

    # 14b. Mismatched project_id
    with pytest.raises(AutoSignupAuthorizationError):
        executor.verify_authorization(proj, "https://acme.example.test/signup", sc, _make_approval(project_id=999, target_domain="example.test"))

    # 14c. Expired approval
    with pytest.raises(AutoSignupAuthorizationError):
        executor.verify_authorization(proj, "https://acme.example.test/signup", sc, _make_approval(target_domain="example.test", expires_delta=timedelta(minutes=-5)))

    # 14d. Empty or mismatched scenario IDs rejected
    with pytest.raises(AutoSignupAuthorizationError):
        executor.verify_authorization(proj, "https://acme.example.test/signup", sc, _make_approval(target_domain="example.test", approved_scenario_ids=[]))
    with pytest.raises(AutoSignupAuthorizationError):
        executor.verify_authorization(proj, "https://acme.example.test/signup", sc, _make_approval(target_domain="example.test", approved_scenario_ids=["SC-OTHER"]))

    # 14e. Production environment rejected
    prod_proj = _make_project("https://acme.example.test", env="production", allowed_domains=["example.test"])
    with pytest.raises(AutoSignupAuthorizationError):
        executor.verify_authorization(prod_proj, "https://acme.example.test/signup", sc, _make_approval(target_domain="example.test"))

    # 12a. Unauthorized domain rejected
    with pytest.raises(AutoSignupAuthorizationError):
        executor.verify_authorization(proj, "https://evil.org/signup", sc, _make_approval(target_domain="example.test"))

    # 12b. Unauthorized tenant subdomain rejected when explicit tenant allowlist is set
    with pytest.raises(AutoSignupAuthorizationError):
        executor.verify_authorization(
            proj,
            "https://beta.example.test/signup",
            sc,
            _make_approval(target_domain="example.test", authorized_tenants=["acme"]),
        )


def test_auto_signup_end_to_end_local_playwright_scenarios() -> None:
    """Covers 1-11, 13, 15-18 against a local HTTP test server."""

    class LocalSignupServer(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            if self.path == "/signup":
                html = """
                <html>
                  <head><title>Workspace Signup</title></head>
                  <body>
                    <form id="signup-form" onsubmit="event.preventDefault(); window.__submitSignup();">
                      <input id="email" name="email" type="email" required />
                      <input id="pw" name="password" type="password" minlength="8" required />
                      <input id="cpw" name="confirm_password" type="password" required />
                      <select id="plan" name="plan" required>
                        <option value="">Choose plan</option>
                        <option value="team">Team</option>
                      </select>
                      <input id="tos" name="accept_terms" type="checkbox" required />
                      <div id="err-box" class="error-message" style="display:none;"></div>
                      <button type="submit" id="submit-btn">Create Account</button>
                    </form>
                    <script>
                      document.cookie = "isolated_test=1; path=/";
                      window.__submitSignup = async () => {
                        const email = document.getElementById('email').value;
                        const pw = document.getElementById('pw').value;
                        const cpw = document.getElementById('cpw').value;
                        const plan = document.getElementById('plan').value;
                        const tos = document.getElementById('tos').checked;
                        const err = document.getElementById('err-box');
                        if (!email || !email.includes('@')) {
                          err.textContent = 'Please enter a valid email address';
                          err.setAttribute('data-error-for', 'email');
                          err.style.display = 'block';
                          return;
                        }
                        if (pw !== cpw) {
                          err.textContent = 'Passwords do not match';
                          err.setAttribute('data-error-for', 'confirm_password');
                          err.style.display = 'block';
                          return;
                        }
                        if (!plan) {
                          err.textContent = 'Please select a plan';
                          err.setAttribute('data-error-for', 'plan');
                          err.style.display = 'block';
                          return;
                        }
                        if (!tos) {
                          err.textContent = 'You must accept terms';
                          err.setAttribute('data-error-for', 'accept_terms');
                          err.style.display = 'block';
                          return;
                        }
                        const resp = await fetch('/api/signup', {
                          method: 'POST',
                          headers: {'Content-Type': 'application/json'},
                          body: JSON.stringify({email})
                        });
                        if (resp.status === 409) {
                          err.textContent = 'An account with this email already exists';
                          err.setAttribute('data-error-for', 'email');
                          err.style.display = 'block';
                          return;
                        }
                        if (resp.status >= 500) {
                          err.textContent = 'Temporary internal processing failure';
                          err.style.display = 'block';
                          return;
                        }
                        window.location.href = '/welcome';
                      };
                    </script>
                  </body>
                </html>
                """
                self._send_html(html)
                return

            if self.path == "/welcome":
                self._send_html("<html><head><title>Welcome</title></head><body><h1>Account Created! Welcome to Workspace</h1></body></html>")
                return

            if self.path == "/signup-multistep":
                html = """
                <html><head><title>Wizard Signup</title></head><body>
                  <div id="step-lbl">Step 1 of 2</div>
                  <form id="wiz" onsubmit="event.preventDefault(); window.location.href='/welcome';">
                    <div id="s1">
                      <input id="fn" name="first_name" type="text" required />
                      <button type="button" id="next-btn" onclick="
                        document.getElementById('s1').style.display='none';
                        document.getElementById('s2').style.display='block';
                      ">Next</button>
                    </div>
                    <div id="s2" style="display:none;">
                      <input id="w_email" name="email" type="email" required />
                      <input id="w_pw" name="password" type="password" required />
                      <button type="submit" id="w_sub">Sign Up</button>
                    </div>
                  </form>
                </body></html>
                """
                self._send_html(html)
                return

            if self.path == "/signup-captcha":
                self._send_html('<html><body><form><input name="email" type="email" /><div class="g-recaptcha" data-sitekey="k"></div><button type="submit">Sign Up</button></form></body></html>')
                return

            if self.path == "/signup-otp":
                self._send_html('<html><body><form><input name="otp" autocomplete="one-time-code" /><button type="submit">Verify</button></form></body></html>')
                return

            if self.path == "/bad-redirect":
                self.send_response(302)
                self.send_header("Location", "http://unauthorized.example.org/phish")
                self.end_headers()
                return

            self.send_response(404)
            self.end_headers()

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length).decode("utf-8") if length else "{}"
            data = json.loads(raw or "{}")
            email = str(data.get("email") or "")
            if email == "dup@example.test":
                self.send_response(409)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"detail":"Email already registered"}')
                return
            if email == "err500@example.test":
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"detail":"Something failed"}')
                return
            self.send_response(201)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status":"created"}')

        def _send_html(self, html: str):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(html.encode("utf-8"))

    class ThreadedTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
        daemon_threads = True

    server = ThreadedTCPServer(("127.0.0.1", 0), LocalSignupServer)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    proj = _make_project(base)
    approval = _make_approval(
        approved_scenario_ids=[
            "SC-POS-01",
            "SC-POS-02",
            "SC-POS-03",
            "SC-NEG-01",
            "SC-NEG-02",
            "SC-NEG-03",
            "SC-NEG-04",
            "SC-NEG-05",
            "SC-NEG-06",
            "SC-NEG-07",
            "SC-NEG-08",
            "SC-NEG-09",
            "SC-NEG-10",
            "SC-NEG-11",
            "SC-NEG-12",
            "SC-DUP-01",
            "SC-500-01",
        ]
    )

    try:
        with BrowserManager(browser_type="chromium", headless=True) as bm:
            executor = AutoSignupExecutor(browser_manager=bm)

            # Discover /signup form via Chunk 2
            ctx = bm.new_context()
            page = ctx.new_page()
            page.goto(f"{base}/signup", wait_until="domcontentloaded")
            form = discover_signup_form(page, probe_dynamic=False)
            bm.close_context(ctx)

            data_res = AutoSignupDataGenerator().generate(form)
            sc_res = AutoSignupScenarioGenerator().generate(form, data_res)

            # 1. Valid positive signup -> EXPECTED_SUCCESS + confirmed + telemetry/evidence + redaction
            pos_sc = sc_res.positive_scenarios[0]
            pos_out = executor.execute_scenario(
                project=proj, target_url=f"{base}/signup", form=form, scenario=pos_sc, approval=approval, allow_local=True
            )
            assert pos_out.execution_state == "COMPLETED"
            assert pos_out.functional_outcome == "PASSED"
            assert pos_out.outcome_classification == "EXPECTED_SUCCESS"
            assert pos_out.account_creation_confirmed == "confirmed"
            assert pos_out.final_url and pos_out.final_url.endswith("/welcome")
            assert len(pos_out.evidence_references) >= 1
            assert any(rid.startswith("req_") for rid in pos_out.request_correlation_ids)
            raw_pw = pos_sc.field_values["password"]
            assert raw_pw not in pos_out.model_dump_json()
            assert bm.active_context_count == 0

            # 2-6. Negative scenarios: invalid email, missing required, password mismatch, unchecked consent, missing dropdown
            neg_by_cond = {s.validation_conditions[0]: s for s in sc_res.negative_scenarios if s.validation_conditions}
            plan_neg = next(
                s for s in sc_res.negative_scenarios
                if s.expected_outcome_detail and "plan" in s.expected_outcome_detail.relevant_fields
            )
            for sc in (
                neg_by_cond["email_missing_at"],
                neg_by_cond["required_field_empty"],
                neg_by_cond["password_mismatch"],
                neg_by_cond["terms_unchecked"],
                plan_neg,
            ):
                out = executor.execute_scenario(
                    project=proj, target_url=f"{base}/signup", form=form, scenario=sc, approval=approval, allow_local=True
                )
                assert out.execution_state == "COMPLETED"
                assert out.functional_outcome == "PASSED"
                assert out.outcome_classification == "EXPECTED_VALIDATION_ERROR"
                assert out.account_creation_confirmed == "not_confirmed"
                assert len(out.validation_errors) >= 1
            assert bm.active_context_count == 0

            # 7. Multi-step form execution
            ctx = bm.new_context()
            page = ctx.new_page()
            page.goto(f"{base}/signup-multistep", wait_until="domcontentloaded")
            ms_form = discover_signup_form(page, max_steps=3, probe_dynamic=False)
            bm.close_context(ctx)
            ms_data = AutoSignupDataGenerator().generate(ms_form)
            ms_sc = AutoSignupScenarioGenerator().generate(ms_form, ms_data).positive_scenarios[0]
            ms_out = executor.execute_scenario(
                project=proj, target_url=f"{base}/signup-multistep", form=ms_form, scenario=ms_sc, approval=approval, allow_local=True
            )
            assert ms_out.functional_outcome == "PASSED"
            assert ms_out.account_creation_confirmed == "confirmed"

            # 8. Duplicate-account rejection with explicit evidence (409 + "already exists")
            dup_sc = pos_sc.model_copy(deep=True)
            dup_sc.scenario_id = "SC-DUP-01"
            dup_sc.outcome_classification = "EXPECTED_DUPLICATE_REJECTION"
            dup_sc.field_values["email"] = "dup@example.test"
            dup_out = executor.execute_scenario(
                project=proj, target_url=f"{base}/signup", form=form, scenario=dup_sc, approval=approval, allow_local=True
            )
            assert dup_out.outcome_classification == "EXPECTED_DUPLICATE_REJECTION"
            assert dup_out.functional_outcome == "PASSED"
            assert dup_out.account_creation_confirmed == "not_confirmed"

            # 9. Ambiguous 500 server error NOT classified as duplicate rejection
            err_sc = pos_sc.model_copy(deep=True)
            err_sc.scenario_id = "SC-500-01"
            err_sc.field_values["email"] = "err500@example.test"
            err_out = executor.execute_scenario(
                project=proj, target_url=f"{base}/signup", form=form, scenario=err_sc, approval=approval, allow_local=True
            )
            assert err_out.outcome_classification != "EXPECTED_DUPLICATE_REJECTION"
            assert err_out.outcome_classification == "INCONCLUSIVE"
            assert err_out.account_creation_confirmed == "unknown"

            # 10. CAPTCHA blocking
            cap_form = SignupFormSchema(page_url=f"{base}/signup-captcha", has_captcha=True, fields=[SignupFieldSchema(name="email", field_type="email", semantic_type="email")])
            cap_out = executor.execute_scenario(
                project=proj, target_url=f"{base}/signup-captcha", form=cap_form, scenario=pos_sc, approval=approval, allow_local=True
            )
            assert cap_out.outcome_classification == "BLOCKED_REQUIRES_INTERVENTION"
            assert cap_out.intervention_required is True
            assert cap_out.intervention_type == "captcha"

            # 11. OTP blocking
            otp_form = SignupFormSchema(page_url=f"{base}/signup-otp", has_otp=True, fields=[SignupFieldSchema(name="otp", field_type="text", semantic_type="otp")])
            otp_out = executor.execute_scenario(
                project=proj, target_url=f"{base}/signup-otp", form=otp_form, scenario=pos_sc, approval=approval, allow_local=True
            )
            assert otp_out.outcome_classification == "BLOCKED_REQUIRES_INTERVENTION"
            assert otp_out.intervention_required is True
            assert otp_out.intervention_type == "otp"

            # 13 & 16. Unauthorized redirect blocked & browser context cleaned up after failure
            bad_out = executor.execute_scenario(
                project=proj, target_url=f"{base}/bad-redirect", form=form, scenario=pos_sc, approval=approval, allow_local=True
            )
            assert bad_out.execution_state == "EXECUTION_ERROR"
            assert bad_out.error_details is not None
            assert bm.active_context_count == 0

            # 15. Context isolation: cookies set in /signup do not leak to another scenario's context
            c1 = bm.new_context()
            p1 = c1.new_page()
            p1.goto(f"{base}/signup", wait_until="domcontentloaded")
            assert len(c1.cookies()) >= 1
            bm.close_context(c1)

            c2 = bm.new_context()
            assert len(c2.cookies()) == 0
            bm.close_context(c2)
            assert bm.active_context_count == 0
    finally:
        server.shutdown()
        server.server_close()
