"""A page that asks to choose a location, branch, company or workspace before the website goes on.

Some websites send every page to such a chooser at the start of a session ("Please select location"). A person
picks one and goes on, so the test does the same: it picks the option it picked before in this run (otherwise the
first one), then opens the page it wanted again. Choosing only sets where the session works; it saves nothing.
"""

from __future__ import annotations

import re
from typing import Any

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

_ASKS_RE = re.compile(
    r"\b(select|choose|pick|switch)\s+(an?\s+|your\s+|the\s+)?"
    r"(location|branch|store|outlet|company|organi[sz]ation|workspace|account|tenant|site|business|team|clinic|venue|office)\b",
    re.I,
)
_PATH_RE = re.compile(
    r"/(select|choose|pick|switch)[-_]?(location|branch|store|outlet|company|organi[sz]ation|workspace|account|tenant|business|team|clinic|venue)s?\b",
    re.I,
)

_FIND_JS = """(wanted) => {
    const shown = (n) => n && n.getClientRects().length > 0 && getComputedStyle(n).visibility !== 'hidden';
    const say = (n) => (n.innerText || n.textContent || '').trim().replace(/\\s+/g, ' ');
    const away = (n) => n.closest('nav, header, footer, aside, [role="navigation"]');
    const clickable = 'a[href], button, [role="button"], [role="option"], [onclick], [wire\\\\:click], [x-on\\\\:click], label';
    const title = [...document.querySelectorAll('h1, h2, [role="heading"]')].filter(shown).map(say).find(Boolean) || document.title;

    // A dropdown with the choices and a button to go on.
    const select = [...document.querySelectorAll('select')].find((s) => shown(s) && !away(s) && s.options.length > 1);
    if (select) {
        const options = [...select.options].filter((o) => o.value && !o.disabled);
        const chosen = options.find((o) => wanted && o.text.trim() === wanted) || options[0];
        const form = select.closest('form') || document;
        const go = [...form.querySelectorAll('button, input[type="submit"], a[href]')].find((b) => shown(b) && !away(b));
        if (chosen && go) {
            select.setAttribute('data-wt-choice', 'select');
            go.setAttribute('data-wt-choice', 'go');
            return { title, choice: chosen.text.trim(), value: chosen.value, kind: 'select', count: options.length };
        }
    }

    // Cards or a list: each choice has its own name; the card, a link or a button around it is clicked.
    const names = [...document.querySelectorAll('h2, h3, h4, h5, strong, .card-title, [class*="title"], [class*="name"]')]
        .filter((n) => shown(n) && !away(n) && say(n) && say(n) !== title && say(n).length <= 80);
    const choices = [];
    for (const name of names) {
        let target = name.closest(clickable);
        if (!target) {
            let up = name;
            for (let i = 0; i < 6 && up && up !== document.body; i++, up = up.parentElement) {
                if (getComputedStyle(up).cursor === 'pointer') { target = up; break; }
                const inner = up.querySelector(clickable);
                if (inner && shown(inner) && !away(inner) && up.querySelectorAll('h2, h3, h4, h5').length <= 1) { target = inner; break; }
            }
        }
        if (target && shown(target) && !choices.some((c) => c.target === target)) choices.push({ name: say(name), target });
    }
    if (choices.length === 0) return { title, choice: null, kind: 'none', count: 0 };
    const chosen = choices.find((c) => wanted && c.name === wanted) || choices[0];
    chosen.target.setAttribute('data-wt-choice', 'go');
    return { title, choice: chosen.name, kind: 'card', count: choices.length };
}"""


def asks_to_choose(page: Page) -> str | None:
    """The question of a chooser page, or None for any other page."""
    try:
        if _PATH_RE.search(page.url):
            return page.title() or "Please choose"
        said = page.evaluate(
            "() => [document.title, ...[...document.querySelectorAll('h1, h2')].map((n) => n.innerText)].join(' | ')"
        )
    except PlaywrightError:
        return None
    match = _ASKS_RE.search(str(said or ""))
    return match.group(0) if match else None


def pass_choice_page(page: Page, ctx: dict[str, Any], *, timeout_ms: int = 15000) -> str | None:
    """Choose on a chooser page like a person would. Returns a note for the report, or None if there was none.

    Raises nothing: when no choice can be made, the test goes on and fails or is blocked with its own reason.
    """
    question = asks_to_choose(page)
    if not question:
        return None
    try:
        found = page.evaluate(_FIND_JS, ctx.get("chosen_option"))
    except PlaywrightError:
        return None
    if not isinstance(found, dict) or not found.get("choice"):
        return None
    before = page.url
    try:
        if found["kind"] == "select":
            page.locator('[data-wt-choice="select"]').select_option(value=found["value"], timeout=timeout_ms)
        page.locator('[data-wt-choice="go"]').first.click(timeout=timeout_ms)
        try:
            page.wait_for_url(lambda url: url != before, timeout=timeout_ms)
        except PlaywrightError:
            pass  # some choosers only reload parts of the page
        page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
    except PlaywrightError:
        return None
    ctx["chosen_option"] = found["choice"]
    return f"The website asked to “{found.get('title') or question}”. The tool chose “{found['choice']}” and went on."
