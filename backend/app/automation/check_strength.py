"""Do the checks of a test prove anything? A check that was true before the test did something would also pass
when the website does nothing at all: "SAVE10" is found on the page although the coupon changes no price.
"""
from typing import Any
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

_MAX_LINES = 12


def _lines(page: Page) -> list[str]:
    try:
        text = page.locator("body").inner_text(timeout=2000)
    except PlaywrightError:
        return []
    return [line for line in (" ".join(raw.split()) for raw in text.split("\n")) if line]


class CheckStrength:
    """Compares the page before the first action with the checks that follow. Opening another page starts anew."""

    def __init__(self, *, expects_refusal: bool) -> None:
        self.expects_refusal = expects_refusal  # staying on the page of the form is what a refusal looks like
        self._before: list[str] | None = None
        self._path = ""
        self._compared: list[str] | None = None  # the page that the last empty check was compared with
        self._empty = 0
        self._real = 0

    def before_action(self, page: Page) -> None:
        if self._before is None:
            self._before, self._path = _lines(page), urlsplit(page.url).path

    def page_opened(self) -> None:
        self._before = None

    def check_passed(self, page: Page, step: dict[str, Any]) -> None:
        action = step.get("action")
        if not str(action or "").startswith("assert_"):
            return
        empty = False
        if self._before:
            if action == "assert_text":
                expected = " ".join(str(step.get("expected_text") or step.get("value") or "").split())
                # Only for the page as a whole: in one part of it the same words can be new.
                empty = bool(expected) and step.get("selector") == "body" and any(expected in line for line in self._before)
            elif action == "assert_url":
                empty = not self.expects_refusal and urlsplit(page.url).path == self._path
        if empty:
            self._empty += 1
            self._compared = self._before
        else:
            self._real += 1

    @property
    def proves_nothing(self) -> bool:
        return self._empty > 0 and self._real == 0

    def comparison(self, page: Page) -> dict[str, list[str]]:
        """What the actions changed on the page, for the review by the AI."""
        before, now = self._compared or [], _lines(page)
        return {
            "new_on_the_page": [line[:160] for line in now if line not in before][:_MAX_LINES],
            "gone_from_the_page": [line[:160] for line in before if line not in now][:_MAX_LINES],
            "numbers_that_stayed_the_same": [
                line[:160] for line in now if line in before and any(c.isdigit() for c in line)
            ][:_MAX_LINES],
        }
