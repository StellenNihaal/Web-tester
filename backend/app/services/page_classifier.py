"""Sorts crawled pages into categories with fixed rules, so it works without the AI."""
import re
from typing import Any

from app.services.website_analyzer import password_form

DEFAULT_PAGE_CATEGORY = "other"

# The first word of the address that matches decides, so /blog/pricing-tips is a resource.
_WORDS: dict[str, frozenset[str]] = {
    "authentication": frozenset(
        "login signin logon signup register registration forgot reset password verify activate sso".split()
    ),
    "pricing": frozenset("pricing price prices plans subscribe".split()),
    "contact": frozenset("contact contacts demo quote enquiry inquiry booking consultation".split()),
    "legal": frozenset("legal privacy terms cookie cookies gdpr disclaimer compliance refund".split()),
    "resources": frozenset(
        "blog blogs resources resource docs documentation help faq faqs support news article articles guide guides "
        "tutorials webinars api learn knowledge".split()
    ),
    "solutions": frozenset("solution solutions industry industries enterprise usecases".split()),
    "product": frozenset(
        "product products platform feature features shop store catalog catalogue category collection collections "
        "services service integrations".split()
    ),
    "company": frozenset(
        "about company team careers career jobs customers clients partners press investors testimonials".split()
    ),
}
_JOINED = {"sign-in": "signin", "log-in": "login", "sign-up": "signup", "use-cases": "usecases"}
_LANGUAGE_RE = re.compile(r"^[a-z]{2}(-[a-z]{2})?$")


def classify_page(page: Any) -> str:
    """Category of one crawled page (anything with route_path, http_status and interactive_elements)."""
    elements = page.interactive_elements if isinstance(page.interactive_elements, dict) else {}
    if elements.get("discovery_status") == "failed" or (page.http_status or 200) >= 400:
        return "error"
    if elements.get("access") == "authenticated":
        return "signed_in"
    if password_form(page) is not None:
        return "authentication"

    path = re.split(r"[?#]", page.route_path.lower(), maxsplit=1)[0]
    segments = [s for s in path.split("/") if s]
    if segments and _LANGUAGE_RE.match(segments[0]):
        segments = segments[1:]
    if not segments:
        return "home"
    for segment in segments:
        for spelled, joined in _JOINED.items():
            segment = segment.replace(spelled, joined)
        for word in re.split(r"[^a-z0-9]+", segment):
            for category, words in _WORDS.items():
                if word in words:
                    return category
    return DEFAULT_PAGE_CATEGORY
