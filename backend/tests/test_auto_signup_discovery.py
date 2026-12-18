import http.server
import socketserver
import threading
from types import SimpleNamespace

import pytest

from app.automation.browser_engine import BrowserConfig, BrowserContextManager, BrowserManager, PageManager
from app.automation.playwright_services import BlockedTestError, NavigationService
from app.schemas.auto_signup import AutoSignupScenario, SignupFormSchema, TenantRedirectInfo
from app.security.target_validation import (
    TargetValidationError,
    extract_tenant_redirect_info,
    is_domain_allowed,
    validate_target_url,
)
from app.services.website_analyzer import classify_signup_field, discover_signup_form


def test_tenant_domain_validation_and_redirect_extraction() -> None:
    """Verify tenant-aware domain boundaries, SSRF blocking, and redirect metadata extraction."""
    # Root domain + authorized tenant subdomain
    assert validate_target_url("https://qwaiting.com/signup", ["qwaiting.com"], allow_local=True)
    assert validate_target_url(
        "https://acme.qwaiting.com./signup",
        ["qwaiting.com"],
        allow_local=True,
        allowed_tenant_subdomains=["acme"],
    )

    # Unauthorized tenant subdomain when explicit tenant allowlist is configured
    with pytest.raises(TargetValidationError):
        validate_target_url(
            "https://beta.qwaiting.com/signup",
            ["qwaiting.com"],
            allow_local=True,
            allowed_tenant_subdomains=["acme"],
        )

    # Suffix tricks and external domains
    assert is_domain_allowed("evilqwaiting.com", ["qwaiting.com"]) is False
    assert is_domain_allowed("qwaiting.com.evil.com", ["qwaiting.com"]) is False
    with pytest.raises(TargetValidationError):
        validate_target_url("https://evilqwaiting.com/signup", ["qwaiting.com"], allow_local=True)
    with pytest.raises(TargetValidationError):
        validate_target_url("https://qwaiting.com.evil.com/signup", ["qwaiting.com"], allow_local=True)
    with pytest.raises(TargetValidationError):
        validate_target_url("https://external.example.org/signup", ["qwaiting.com"], allow_local=True)

    # Private and loopback IP rejections when allow_local=False
    with pytest.raises(TargetValidationError):
        validate_target_url("http://10.0.0.5/signup", None, allow_local=False)
    with pytest.raises(TargetValidationError):
        validate_target_url("http://192.168.1.10/signup", None, allow_local=False)
    with pytest.raises(TargetValidationError):
        validate_target_url("http://127.0.0.1/signup", None, allow_local=False)
    with pytest.raises(TargetValidationError):
        validate_target_url("http://localhost/signup", None, allow_local=False)

    # Backward compatibility when allowed_tenant_subdomains is None
    assert is_domain_allowed("any-sub.qwaiting.com", ["qwaiting.com"]) is True

    # Tenant redirect info extraction
    info_dict = extract_tenant_redirect_info(
        "https://qwaiting.com/signup",
        "https://acme.qwaiting.com/signup",
        allowed_domains=["qwaiting.com"],
        allowed_tenant_subdomains=["acme"],
        redirect_chain=["https://qwaiting.com/signup", "https://acme.qwaiting.com/signup"],
    )
    info = TenantRedirectInfo(**info_dict)
    assert info.original_url == "https://qwaiting.com/signup"
    assert info.final_url == "https://acme.qwaiting.com/signup"
    assert info.root_domain == "qwaiting.com"
    assert info.tenant_id == "acme"
    assert info.redirect_chain == ["https://qwaiting.com/signup", "https://acme.qwaiting.com/signup"]


def test_navigation_service_multihop_redirect_validation() -> None:
    """Verify NavigationService validates every redirect hop and blocks unauthorized/SSRF hops."""

    class RedirectHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            if self.path == "/start-ok":
                self.send_response(302)
                self.send_header("Location", "/hop-ok")
                self.end_headers()
                return
            if self.path == "/hop-ok":
                self.send_response(302)
                self.send_header("Location", "/signup-final")
                self.end_headers()
                return
            if self.path == "/signup-final":
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<html><body><h1>Final Signup</h1></body></html>")
                return
            if self.path == "/start-bad-hop":
                self.send_response(302)
                self.send_header("Location", "http://evil.example.org/phish")
                self.end_headers()
                return
            if self.path == "/start-private-hop":
                self.send_response(302)
                self.send_header("Location", "http://10.255.255.1/internal")
                self.end_headers()
                return
            self.send_response(404)
            self.end_headers()

    class ThreadedTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
        daemon_threads = True

    server = ThreadedTCPServer(("127.0.0.1", 0), RedirectHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        with BrowserManager(browser_type="chromium", headless=True) as bm:
            ctx_mgr = BrowserContextManager(bm)
            cfg = BrowserConfig(record_video=False, record_trace=False)
            ctx_obj = ctx_mgr.open_isolated_context(cfg)
            try:
                page = PageManager.create_page(ctx_obj, console_errors=[], network_errors=[])
                nav_ctx = {
                    "allowed_domains": ["127.0.0.1"],
                    "allow_local": True,
                    "navigation_timeout_ms": 10000,
                    "element_timeout_ms": 5000,
                    "max_navigation_retries": 0,
                }
                NavigationService.navigate(page, f"http://127.0.0.1:{port}/start-ok", nav_ctx)
                r_info = TenantRedirectInfo(**nav_ctx["last_redirect_info"])
                assert r_info.final_url.endswith("/signup-final")
                assert len(r_info.redirect_chain) >= 3

                with pytest.raises(BlockedTestError):
                    NavigationService.navigate(page, f"http://127.0.0.1:{port}/start-bad-hop", nav_ctx)

                with pytest.raises(BlockedTestError):
                    NavigationService.navigate(page, f"http://127.0.0.1:{port}/start-private-hop", nav_ctx)
            finally:
                ctx_mgr.finalize_and_close(ctx_obj)
    finally:
        server.shutdown()
        server.server_close()


def test_asset_redirects_are_not_treated_as_the_page_leaving_the_site() -> None:
    """A CDN script may redirect to another public host; a private address and the page itself may not."""

    class FakePage:
        main_frame = object()
        url = "https://example.com/"

        def __init__(self, location: str, *, is_page: bool) -> None:
            self.listener = None
            self.redirect = SimpleNamespace(
                status=302,
                url="https://cdn.example.com/lib@next.js",
                headers={"location": location},
                frame=self.main_frame,
                request=SimpleNamespace(is_navigation_request=lambda: is_page),
            )

        def on(self, _event, listener):
            self.listener = listener

        def remove_listener(self, _event, _listener):
            self.listener = None

        def goto(self, *_args, **_kwargs):
            self.listener(self.redirect)

        def evaluate(self, _script):
            return {"hasBody": True, "textLen": 10, "childCount": 1}

        def wait_for_function(self, *_args, **_kwargs):
            return None

    def navigate(location: str, *, is_page: bool) -> dict:
        ctx = {"allowed_domains": ["example.com"], "allow_local": False, "max_navigation_retries": 0}
        page = FakePage(location, is_page=is_page)
        page.redirect.url = "https://93.184.216.34/lib@next.js"
        NavigationService.navigate(page, "https://example.com/", ctx)
        return ctx

    ctx = navigate("https://93.184.216.34/lib@3.0.0.js", is_page=False)
    assert "93.184.216.34" not in str(ctx["last_redirect_info"]), "an asset is not part of the page's redirect chain"
    with pytest.raises(BlockedTestError, match="allowed domains"):
        navigate("https://93.184.216.34/lib@3.0.0.js", is_page=True)
    with pytest.raises(BlockedTestError, match="restricted IP"):
        navigate("http://10.255.255.1/internal.js", is_page=False)


def test_signup_form_discovery_controls_dynamic_and_multistep() -> None:
    """Verify discovery of native/ARIA/conditional/dynamic/multi-step signup forms and CAPTCHA/OTP."""

    class SignupHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            if self.path == "/signup-complex":
                html = """
                <html>
                  <head><title>Create Workspace Account</title></head>
                  <body>
                    <form id="signup-form" action="/api/register" method="post">
                      <input type="hidden" name="csrf_token" value="synthetic" />
                      <label for="email">Work Email</label>
                      <input id="email" name="email" type="email" autocomplete="email" required placeholder="you@company.com" />
                      <label for="pw">Password</label>
                      <input id="pw" name="password" type="password" minlength="8" required />
                      <label for="cpw">Confirm Password</label>
                      <input id="cpw" name="confirm_password" type="password" required />
                      <label for="org">Company Name</label>
                      <input id="org" name="organization" type="text" />

                      <label for="plan">Account Type</label>
                      <select id="plan" name="account_type">
                        <option value="">Choose</option>
                        <option value="enterprise">Enterprise</option>
                      </select>
                      <div id="cond-wrap" style="display:none;">
                        <label for="tenant_slug">Tenant Subdomain</label>
                        <input id="tenant_slug" name="tenant_subdomain" type="text" />
                      </div>

                      <div role="radiogroup" aria-label="Team Size">
                        <label><input type="radio" name="team_size" value="1-10" /> 1-10</label>
                        <label><input type="radio" name="team_size" value="11-50" /> 11-50</label>
                      </div>

                      <div role="combobox" id="role-combo" aria-label="Primary Role" aria-controls="role-list">Select role</div>
                      <ul id="role-list" role="listbox">
                        <li role="option" data-value="admin">Admin</li>
                        <li role="option" data-value="qa">QA Engineer</li>
                      </ul>

                      <label><input type="checkbox" name="interests" value="web" /> Web Testing</label>
                      <label><input type="checkbox" name="interests" value="api" /> API Testing</label>
                      <label><input type="checkbox" id="tos" name="accept_terms" required /> I agree to Terms and Conditions</label>

                      <div id="dyn-slot"></div>
                      <button type="submit" id="btn-submit">Create Account</button>
                    </form>
                    <script>
                      document.getElementById('plan').addEventListener('change', (e) => {
                        if (e.target.value === 'enterprise') {
                          document.getElementById('cond-wrap').style.display = 'block';
                        }
                      });
                      setTimeout(() => {
                        const inp = document.createElement('input');
                        inp.type = 'tel';
                        inp.name = 'phone';
                        inp.placeholder = 'Phone Number';
                        document.getElementById('dyn-slot').appendChild(inp);
                      }, 40);
                    </script>
                  </body>
                </html>
                """
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(html.encode("utf-8"))
                return

            if self.path == "/signup-multistep":
                html = """
                <html>
                  <head><title>Multi-Step Signup</title></head>
                  <body>
                    <div id="step-indicator">Step 1 of 3</div>
                    <form id="wizard-form" onsubmit="event.preventDefault(); window.__submitted = true;">
                      <div id="step-1">
                        <label for="fname">First Name</label>
                        <input id="fname" name="first_name" type="text" required />
                        <label for="lname">Last Name</label>
                        <input id="lname" name="last_name" type="text" required />
                        <button type="button" id="next-1" onclick="
                          document.getElementById('step-1').style.display='none';
                          document.getElementById('step-2').style.display='block';
                          document.getElementById('step-indicator').innerText='Step 2 of 3';
                        ">Next</button>
                      </div>
                      <div id="step-2" style="display:none;">
                        <label for="w_email">Email</label>
                        <input id="w_email" name="email" type="email" required />
                        <label for="w_pw">Password</label>
                        <input id="w_pw" name="password" type="password" required />
                        <button type="button" id="next-2" onclick="
                          document.getElementById('step-2').style.display='none';
                          document.getElementById('step-3').style.display='block';
                          document.getElementById('step-indicator').innerText='Step 3 of 3';
                        ">Continue</button>
                      </div>
                      <div id="step-3" style="display:none;">
                        <label for="otp_code">Verification Code (OTP)</label>
                        <input id="otp_code" name="otp" autocomplete="one-time-code" type="text" required />
                        <div class="g-recaptcha" data-sitekey="synthetic-key"></div>
                        <button type="submit" id="final-signup">Sign Up</button>
                      </div>
                    </form>
                  </body>
                </html>
                """
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(html.encode("utf-8"))
                return

            self.send_response(404)
            self.end_headers()

    class ThreadedTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
        daemon_threads = True

    server = ThreadedTCPServer(("127.0.0.1", 0), SignupHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        with BrowserManager(browser_type="chromium", headless=True) as bm:
            ctx_mgr = BrowserContextManager(bm)
            cfg = BrowserConfig(record_video=False, record_trace=False)
            ctx_obj = ctx_mgr.open_isolated_context(cfg)
            try:
                page = PageManager.create_page(ctx_obj, console_errors=[], network_errors=[])

                # 1. Complex single-page signup with hidden, conditional, dynamic, ARIA, radio, checkbox, and ToS
                page.goto(f"http://127.0.0.1:{port}/signup-complex", wait_until="domcontentloaded")
                page.wait_for_selector('input[name="phone"]', timeout=3000)

                schema: SignupFormSchema = discover_signup_form(page, probe_dynamic=True)
                assert schema.form_id == "signup-form"
                assert schema.http_method == "post"
                assert schema.submit_button is not None
                by_name = {f.name: f for f in schema.fields}

                assert by_name["email"].semantic_type == "email" and by_name["email"].required is True
                assert by_name["password"].semantic_type == "password"
                assert by_name["password"].validation_attributes.get("minlength") == "8"
                assert by_name["confirm_password"].semantic_type == "confirm_password"
                assert by_name["organization"].semantic_type == "organization"
                assert by_name["phone"].semantic_type == "phone"
                assert by_name["csrf_token"].field_type == "hidden" and by_name["csrf_token"].visible is False
                assert by_name["accept_terms"].semantic_type == "terms_and_conditions"
                assert by_name["team_size"].field_type == "radio" and len(by_name["team_size"].options) == 2
                assert by_name["interests"].field_type == "checkbox" and len(by_name["interests"].options) == 2
                assert by_name["role-combo"].field_type == "combobox" and len(by_name["role-combo"].options) == 2
                assert by_name["tenant_subdomain"].semantic_type == "tenant"
                assert by_name["tenant_subdomain"].conditional is True

                # 2. Multi-step signup with OTP and CAPTCHA on Step 3 (stops without submitting)
                page.goto(f"http://127.0.0.1:{port}/signup-multistep", wait_until="domcontentloaded")
                ms_schema = discover_signup_form(page, max_steps=5, probe_dynamic=False)
                assert ms_schema.total_detected_steps == 3
                assert ms_schema.has_captcha is True
                assert ms_schema.has_otp is True
                assert any(f.semantic_type == "first_name" and f.step_number == 1 for f in ms_schema.fields)
                assert any(f.semantic_type == "email" and f.step_number == 2 for f in ms_schema.fields)
                assert any(f.semantic_type == "otp" and f.step_number == 3 for f in ms_schema.fields)
                assert page.evaluate("() => Boolean(window.__submitted)") is False
            finally:
                ctx_mgr.finalize_and_close(ctx_obj)
    finally:
        server.shutdown()
        server.server_close()


def test_auto_signup_scenario_and_field_classification_schemas() -> None:
    """Verify Pydantic AutoSignupScenario validation and semantic classification edge cases."""
    assert classify_signup_field({"field_type": "text", "placeholder": "Enter username"}) == "username"
    assert classify_signup_field({"field_type": "text", "label": "Full Name"}) == "name"
    assert classify_signup_field({"field_type": "text", "name": "xyz_field"}) == "unknown"

    scenario = AutoSignupScenario(
        scenario_id="AS-NEG-01",
        category="negative",
        description="Submit invalid email format",
        expected_outcome="Validation error shown for email field",
        field_values={"email": "not-an-email"},
        validation_conditions=["email_invalid_message_visible"],
    )
    assert scenario.category == "negative"
