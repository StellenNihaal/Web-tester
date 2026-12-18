"""Frontend tests built straight from the crawled pages, so login, sign-up and every page are covered without AI."""
from typing import Any
from urllib.parse import urlparse

from app.models.discovery import DiscoveredPage
from app.schemas.auto_signup import SignupFieldSchema
from app.schemas.test_generation import FrontendActionStep, FrontendGeneratedCase
from app.services.prompt_templates import _NOT_FILLABLE_TYPES, _field_selector
from app.services.website_analyzer import classify_signup_field

_IDENTITY_FIELDS = ("email", "username", "name", "first_name", "last_name", "password", "confirm_password")
_MADE_UP_PASSWORD = "QaTest!9aZ2x"


def _step(action: str, **params: Any) -> FrontendActionStep:
    return FrontendActionStep(action=action, **params)


def _fields(form: dict[str, Any]) -> list[tuple[str, str, dict[str, Any]]]:
    """(meaning, selector, field) of every field a person can fill in."""
    found = []
    for item in form.get("fields") or []:
        if not isinstance(item, dict) or item.get("type") in _NOT_FILLABLE_TYPES or item.get("visible") is False:
            continue
        selector = _field_selector(item, form.get("id"))
        if selector:
            found.append((classify_signup_field({**item, "field_type": item.get("type")}), selector, item))
    return found


def _submit_selector(password_selector: str) -> str:
    form = f"form:has({password_selector})"
    return f'{form} button[type="submit"], {form} input[type="submit"], {form} button:not([type])'


def is_signup_form(form: dict[str, Any], route: str) -> bool:
    kinds = {kind for kind, _, _ in _fields(form)}
    signup_route = any(word in route.lower().replace("-", "") for word in ("signup", "register", "registration"))
    return signup_route or bool(kinds & {"confirm_password", "name", "first_name"})


def login_case(
    page: DiscoveredPage, form: dict[str, Any], *, has_account: bool, landing_url: str | None
) -> FrontendGeneratedCase | None:
    """Log in with the saved account, or with a made-up one when there is none."""
    by_kind = {kind: selector for kind, selector, _ in reversed(_fields(form))}
    user = by_kind.get("email") or by_kind.get("username") or by_kind.get("unknown")
    password = by_kind.get("password")
    if not user or not password:
        return None
    steps = [
        _step("navigate", url=page.route_path),
        _step("fill", selector=user, value="{{AUTH_USERNAME}}" if has_account else "qa.unknown@example.com"),
        _step("fill", selector=password, value="{{AUTH_PASSWORD}}" if has_account else _MADE_UP_PASSWORD),
        _step("click", selector=_submit_selector(password)),
    ]
    if has_account:
        steps.append(_step("assert_hidden", selector=password))
        landing = urlparse(landing_url or "").path
        if landing and landing != urlparse(page.route_path).path:
            steps.append(_step("assert_url", url=landing))
        title, expected = "Log in with the test account", "The login form disappears and the signed-in page opens."
    else:
        steps += [_step("assert_visible", selector=password), _step("assert_url", url=page.route_path)]
        title, expected = "Log in with an unknown account", "The site refuses the login and keeps showing the form."
    return FrontendGeneratedCase(
        test_case_id="FE-001",
        title=title,
        description="Fills in the login form, submits it and checks the result.",
        category="authentication",
        priority="P0",
        severity="critical",
        target_route=page.route_path,
        preconditions=["The project has a saved login."] if has_account else [],
        steps=steps,
        expected_result=expected,
        session="anonymous",
        # A refused login may be reported by the browser as a console error.
        checks={"fail_on_console_error": has_account, "fail_on_network_5xx": True},
    )


def existing_account_signup_case(page: DiscoveredPage, form: dict[str, Any]) -> FrontendGeneratedCase | None:
    """Complete and submit the sign-up form with the address of the saved account, so no new account is made."""
    from app.services.auto_signup_data_generator import AutoSignupDataGenerator  # it imports the test generator

    generator = AutoSignupDataGenerator(use_ai=False)
    steps = [_step("navigate", url=page.route_path)]
    password_selector = None
    has_email = False
    for kind, selector, item in _fields(form):
        mandatory = item.get("required") or "*" in f"{item.get('label') or ''} {item.get('placeholder') or ''}"
        if not mandatory and kind not in (*_IDENTITY_FIELDS, "terms_and_conditions"):
            continue
        input_type = str(item.get("type") or "text")
        if kind in ("captcha", "otp") or input_type == "file":
            return None
        if kind == "email":
            has_email = True
            steps.append(_step("fill", selector=selector, value="{{AUTH_USERNAME}}"))
        elif kind in ("password", "confirm_password"):
            password_selector = password_selector or selector
            steps.append(_step("fill", selector=selector, value=_MADE_UP_PASSWORD))
        elif input_type in ("checkbox", "radio"):
            steps.append(_step("check", selector=selector))
        else:
            options = [o for o in item.get("options") or [] if isinstance(o, dict)]
            value = generator._generate_valid_value(
                SignupFieldSchema(
                    name=item.get("name") or item.get("id"), field_type=input_type, options=options, semantic_type=kind
                ),
                "dup",
            ).value
            is_select = item.get("tag") == "select" or input_type.startswith("select")
            steps.append(_step("select" if is_select else "fill", selector=selector, value=str(value)))
    if not has_email or password_selector is None:
        return None
    steps += [
        _step("click", selector=_submit_selector(password_selector)),
        _step("assert_url", url=page.route_path),
    ]
    return FrontendGeneratedCase(
        test_case_id="FE-001",
        title="Sign up with an address that already has an account",
        description=(
            "Fills in every mandatory sign-up field with valid data and submits the form, using the test account's "
            "own address so that the site must refuse a second account."
        ),
        category="authentication",
        priority="P0",
        severity="critical",
        target_route=page.route_path,
        preconditions=["The project has a saved login whose username is an email address."],
        steps=steps,
        expected_result="No second account is created: the sign-up page stays open.",
        session="anonymous",
        checks={"fail_on_console_error": False, "fail_on_network_5xx": True},
    )


def page_opens_case(page: DiscoveredPage) -> FrontendGeneratedCase:
    """The least every page gets: it opens at its own address with the title the crawler saw."""
    steps = [_step("navigate", url=page.route_path), _step("assert_visible", selector="body")]
    if page.title:
        steps.append(_step("assert_title", expected_text=page.title))
    steps.append(_step("assert_url", url=page.route_path))
    return FrontendGeneratedCase(
        test_case_id="FE-001",
        title=f"Page opens: {page.route_path}"[:200],
        description="Opens the page and checks that it is shown with its expected title and address.",
        category="navigation",
        priority="P2",
        severity="medium",
        target_route=page.route_path,
        steps=steps,
        expected_result="The page opens without errors.",
    )
