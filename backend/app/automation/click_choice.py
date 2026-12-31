"""Decides at the moment of a click whether the element found is the one the approved test means.

An approved step names its target twice: by a selector, which only fits the page as it was when crawled, and in
plain words ("Save button"). The words say what was approved, so they decide:

* the element's own name fits the words: click it;
* it does not fit, or the element is gone, and exactly one other element has the wanted name: click that one;
* it would delete, pay or sign out although the words do not say so: do not click;
* otherwise the approved element is clicked as before, because names can also be in another language.

The rules are fixed. Nothing here asks an AI or runs code from one.
"""
import re
from typing import Any

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Frame, Locator, Page

_FILLER = frozenset(
    "a an the to of on in for and or with at by button buttons btn link tab icon control option item menu element field "
    "click clickable page navigation main top primary pagination first".split()
)
RISKY_RE = re.compile(
    r"\b(delete|remove|destroy|erase|wipe|terminate|deactivate|unsubscribe|pay|buy|purchase|checkout|"
    r"log ?out|sign ?out|cancel (subscription|booking|account|appointment))\b",
    re.I,
)
_CLICKABLE = (
    "button, a[href], input[type=submit], input[type=button], [role=button], [role=link], [role=tab], "
    "[role=menuitem], [onclick], [wire\\:click]"
)
_NAME_JS = """(el) => [el.innerText || '', el.getAttribute('aria-label') || '', el.getAttribute('title') || '',
    ['INPUT', 'BUTTON'].includes(el.tagName) ? (el.value || '') : ''].map((t) => t.trim().replace(/\\s+/g, ' ')).find(Boolean) || ''"""
_CANDIDATES_JS = """(all) => {
    const name = %s;
    const found = [];
    all.forEach((el, index) => {
        const box = el.getBoundingClientRect();
        if (box.width < 3 || box.height < 3 || getComputedStyle(el).visibility === 'hidden') return;
        if (el.disabled || el.getAttribute('aria-disabled') === 'true' || el.closest('.phpdebugbar')) return;
        if (all.some((other) => other !== el && el.contains(other))) return;
        if (el.tagName === 'A' && el.host && el.host !== location.host) return;
        // Covered, for example by an open pop-up or form: a user could not click it, so it is not the one meant.
        const x = box.left + box.width / 2, y = box.top + box.height / 2;
        if (x >= 0 && y >= 0 && x < innerWidth && y < innerHeight) {
            const top = document.elementFromPoint(x, y);
            if (top && top !== el && !el.contains(top) && !top.contains(el)) return;
        }
        found.push({index, name: name(el).slice(0, 120),
            menu: !!el.closest('nav, header, aside, footer, [role="navigation"]')});
    });
    return found;
}""" % _NAME_JS
_CLOSE_JS = """(target) => {
    const box = target.getBoundingClientRect();
    const top = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
    if (!top || top === target || target.contains(top)) return null;
    let layer = null;
    for (let n = top; n && n !== document.body; n = n.parentElement) {
        if (n.contains(target)) break;
        if (n.matches('dialog, [role="dialog"], [aria-modal="true"]') || getComputedStyle(n).position === 'fixed') layer = n;
    }
    if (!layer) return null;
    const shown = (n) => n.getClientRects().length > 0;
    // The grey background is often next to the pop-up and not around it.
    const layers = [layer, ...Array.from(document.querySelectorAll('dialog, [role="dialog"], [aria-modal="true"]')).filter(shown)];
    const closing = /^(close|dismiss|skip|no,? thanks|not now|(maybe )?later|got it|reject all|decline|(only|accept) necessary.*|necessary only|[x\\u00d7\\u2715\\u2716])( (this|the|welcome|cookie|for|now|pop-?up|window|dialog|modal|banner|message|notice|tour|tutorial))*$/i;
    for (const l of layers) {
        if (/captcha/i.test(l.outerHTML) || l.querySelector('input:not([type=hidden]):not([type=checkbox]), textarea, select')) continue;
        for (const b of l.querySelectorAll('button, a, [role="button"]')) {
            const name = (%s)(b);
            if (shown(b) && closing.test(name)) return b;
        }
    }
    return null;
}""" % _NAME_JS
_DIALOGS_JS = """() => Array.from(document.querySelectorAll('dialog, [role="dialog"], [aria-modal="true"], .modal, .swal2-popup'))
    .filter((n) => n.getClientRects().length > 0 && getComputedStyle(n).visibility !== 'hidden').length"""


class RiskyClickError(Exception):
    """The element would do something that the approved test does not mention."""


def _words(text: str) -> set[str]:
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    words = re.findall(r"[^\W_]+", re.sub(r"(?i)\b(log|sign)[ -](in|out|up)\b", r"\1\2", text).lower())
    return {w[:-1] if len(w) > 4 and w.endswith("s") and not w.endswith("ss") else w for w in words} - _FILLER


def wanted_name(step: dict[str, Any]) -> str:
    keys = ("target_description", "accessible_name", "name", "text")
    return next((str(step[k]).strip() for k in keys if str(step.get(k) or "").strip()), "")


def name_of(locator: Locator) -> str:
    try:
        return str(locator.evaluate(_NAME_JS) or "")[:120]
    except PlaywrightError:
        return ""


# "Login With Gmail" is another way to sign in: never the button a test means by "Login".
_OTHER_SIGN_IN_RE = re.compile(
    r"\b(g-?mail|google|facebook|apple|microsoft|azure|outlook|github|gitlab|linkedin|twitter|x\.com|okta|sso|saml|otp|magic link)\b",
    re.I,
)


def find_by_name(root: Page | Frame, wanted: str) -> tuple[Locator, str] | None:
    """The only element that a user would call `wanted`, or None when there is none or more than one."""
    words = _words(wanted)
    if not words:
        return None
    everything = root.locator(_CLICKABLE)
    try:
        candidates = everything.evaluate_all(_CANDIDATES_JS)
    except PlaywrightError:
        return None
    fitting = []
    for candidate in candidates:
        extra = len(_words(candidate["name"]) - words)
        if words <= _words(candidate["name"]) and extra <= 2:
            if _OTHER_SIGN_IN_RE.search(candidate["name"]) and not _OTHER_SIGN_IN_RE.search(wanted):
                continue
            if not RISKY_RE.search(candidate["name"]) or RISKY_RE.search(wanted):
                fitting.append((extra, candidate))
    closest = [c for extra, c in fitting if extra == min(e for e, _ in fitting)]
    if len(closest) > 1:  # the page itself before its menus
        closest = [c for c in closest if not c["menu"]]
    if len(closest) != 1:
        return None
    return everything.nth(closest[0]["index"]), closest[0]["name"]


def choose(root: Page | Frame, step: dict[str, Any], found: Locator) -> tuple[Locator, str | None]:
    """The element to click, and a sentence for the report when it is not the one that the selector led to."""
    wanted, actual = wanted_name(step), name_of(found)
    words, shown = _words(wanted), _words(actual)
    if not words or RISKY_RE.search(wanted):
        return found, None
    risky = bool(RISKY_RE.search(actual)) or bool(_OTHER_SIGN_IN_RE.search(actual) and not _OTHER_SIGN_IN_RE.search(wanted))
    # "Save" fits "Save settings" and the other way round; "Discard changes" does not fit "Save changes".
    if not risky and shown and (words <= shown or shown <= words):
        return found, None
    other = find_by_name(root, wanted) if step.get("allow_self_heal", True) else None
    if other is not None:
        instead = f"“{actual}”" if actual else "a button without a name"
        return other[0], f"The saved place now belongs to {instead}, so the tool looked for the {wanted} and used “{other[1]}”."
    if risky:
        raise RiskyClickError(
            f"Not clicked on purpose: the test wants '{wanted}', but this button is called '{actual}'."
        )
    return found, None


def dialogs_open(page: Page) -> int:
    try:
        return int(page.evaluate(_DIALOGS_JS))
    except (PlaywrightError, TypeError, ValueError):
        return 0


def close_pop_up(page: Page, target: Locator) -> str | None:
    """Close a welcome or cookie pop-up that lies over `target`; returns what was clicked for that.

    Only a button that plainly closes is used, never one that agrees to something. A pop-up with fields to fill in
    and a CAPTCHA stay.
    """
    try:
        button = target.evaluate_handle(_CLOSE_JS).as_element()
        if button is None:
            return None
        name = str(button.evaluate(_NAME_JS) or "")[:60]
        button.click(timeout=3000)
        page.wait_for_timeout(500)
        return name
    except PlaywrightError:
        return None
