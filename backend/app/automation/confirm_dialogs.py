"""Answers a website's "Are you sure?" question that the test's own change brought up, like a person would.

"Yes" only when the approved test may change data (it is marked destructive, and the project is not production);
otherwise "No", and the test stops with that reason. A plain message with only an OK button ("Saved!") is closed,
so it does not cover the next step. A question that the test's next step answers itself is left alone.
"""

from __future__ import annotations

import re
from typing import Any

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

_FIND_JS = """() => {
    const shown = (n) => n && n.getClientRects().length > 0 && getComputedStyle(n).visibility !== 'hidden';
    const name = (b) => (b.innerText || b.value || b.getAttribute('aria-label') || '').trim().replace(/\\s+/g, ' ');
    const boxes = [...document.querySelectorAll('.swal2-popup, dialog[open], [role="dialog"], [role="alertdialog"], [aria-modal="true"], .modal.show')]
        .filter(shown);
    for (const box of boxes) {
        // A form, not a question. SweetAlert keeps hidden fields in every pop-up: only fields one can see count.
        if ([...box.querySelectorAll('input:not([type=hidden]):not([type=checkbox]), textarea, select')].some(shown)) continue;
        const buttons = [...box.querySelectorAll('button, a, [role="button"]')].filter((b) => shown(b) && name(b));
        const yes = box.querySelector('.swal2-confirm') || buttons.find((b) => /^(yes|ok|okay|confirm|continue|proceed|sure|i'?m sure|yes,? .{0,30}|change|update|save|apply|delete|remove)$/i.test(name(b)));
        const no = box.querySelector('.swal2-cancel') || buttons.find((b) => /^(no|cancel|close|not now|keep|go back|no,? .{0,30})$/i.test(name(b)));
        // The question only, without the names of the buttons.
        const said = [...box.querySelectorAll('.swal2-title, .swal2-html-container, .modal-title, .modal-body, h1, h2, h3, h4, p')]
            .filter(shown).map((n) => (n.innerText || '').trim().replace(/\\s+/g, ' ')).filter(Boolean);
        const text = [...new Set(said)].join(' ').slice(0, 160);
        if (!yes || !shown(yes)) continue;
        const marker = 'wt-answer-' + Math.random().toString(36).slice(2);
        yes.setAttribute('data-wt-answer', marker + '-yes');
        if (no && shown(no)) no.setAttribute('data-wt-answer', marker + '-no');
        const passing = box.matches('.swal2-popup, [role="alertdialog"]');  // an alert that comes and goes
        return { text, yes: name(yes), no: no && shown(no) ? name(no) : null, marker, passing };
    }
    return null;
}"""

_QUESTION_RE = re.compile(r"are you sure|confirm|do you (really )?want|cannot be undone|can't be undone|proceed|continue\?", re.I)
_ANSWERS_ITSELF_RE = re.compile(r"swal|confirm|dialog|modal|\byes\b|\bok\b|\bcancel\b|\bproceed\b", re.I)


def _find(page: Page) -> dict[str, Any] | None:
    try:
        found = page.evaluate(_FIND_JS)
    except PlaywrightError:
        return None
    return found if isinstance(found, dict) else None


def _press(page: Page, marker: str, which: str = "yes") -> None:
    """Click a button of the message. One that is gone already (closed meanwhile, or the website went on to
    another page) is no problem: the message is closed, which is what the click was for."""
    button = page.locator(f'[data-wt-answer="{marker}-{which}"]')
    try:
        button.click(timeout=3000)
    except PlaywrightError:
        try:
            still_there = button.count() > 0 and button.first.is_visible()
        except PlaywrightError:
            still_there = False  # the page changed while asking
        if still_there:
            raise


def next_step_answers_it(step: dict[str, Any] | None) -> bool:
    if not step or step.get("action") not in ("click", "press", "double_click"):
        return False
    words = " ".join(str(step.get(k) or "") for k in ("selector", "target_description", "text", "name", "accessible_name"))
    return bool(_ANSWERS_ITSELF_RE.search(words))


def close_leftover_message(page: Page, ctx: dict[str, Any], step: dict[str, Any] | None) -> bool:
    """Before the next action: close a message with only an OK button ("Saved Successfully") that came up late
    and still covers the page. A question is never answered here, and a step that clicks the message itself
    is left to do it."""
    if next_step_answers_it(step):
        return False
    found = _find(page)
    if not found or found.get("no") or not found.get("passing"):
        return False
    if _QUESTION_RE.search(found.get("text") or ""):
        return False
    marker = found["marker"]
    ctx.setdefault("page_messages", []).append(found["text"])
    try:
        _press(page, marker)
        page.wait_for_timeout(300)
    except PlaywrightError:
        return False
    return True


_LATE_MESSAGE = ".swal2-container .swal2-popup, [role='alertdialog']"


def close_late_messages(page: Page, ctx: dict[str, Any], acting_steps: frozenset[str]) -> None:
    """A "Saved Successfully" that comes up while a click or toggle is already waiting is closed with OK, so the
    step can go on (Playwright calls this whenever the message covers what a step acts on). Only during steps that
    click or type: a check step may be looking at the message itself. Never a question."""

    def handle(_found: Any) -> None:
        step = ctx.get("current_step") or {}
        if ctx.get("answering"):
            return  # answer_confirmation is closing this message itself
        if step.get("action") in acting_steps and close_leftover_message(page, ctx, step):
            ctx.setdefault("notes", []).append(
                f"The website's message “{ctx['page_messages'][-1]}” came up over the page, so the tool closed it with OK."
            )

    try:
        page.add_locator_handler(page.locator(_LATE_MESSAGE).first, handle, no_wait_after=True)
    except PlaywrightError:
        pass


def answer_confirmation(page: Page, ctx: dict[str, Any], *, wait_ms: int = 800) -> str | None:
    """Answer the question or close the message the last change brought up. Returns a note for the report."""
    if next_step_answers_it(ctx.get("next_step")):
        return None
    ctx["answering"] = True
    try:
        return _answer(page, ctx, wait_ms)
    finally:
        ctx["answering"] = False


def _answer(page: Page, ctx: dict[str, Any], wait_ms: int) -> str | None:
    found = None
    for _ in range(max(1, wait_ms // 100)):
        found = _find(page)
        if found:
            break
        page.wait_for_timeout(100)
    if not found:
        return None
    marker, text = found["marker"], found["text"] or "the website asked to confirm"
    is_question = bool(found.get("no")) or bool(_QUESTION_RE.search(text))
    if not is_question:
        if not found.get("passing"):
            return None  # a window the test opened on purpose stays open for its next steps
        ctx.setdefault("page_messages", []).append(text)  # only an OK button: a message such as "Saved!"
        _press(page, marker)
        page.wait_for_timeout(300)
        return None
    if ctx.get("may_change_data"):
        _press(page, marker)
        page.wait_for_timeout(600)
        then = _find(page)  # often a "Saved!" message follows
        if then and not then.get("no"):
            ctx.setdefault("page_messages", []).append(then["text"])
            _press(page, then["marker"])
        return f"The website asked “{text}”. The tool answered “{found['yes']}”."
    from app.automation.playwright_services import BlockedTestError  # that module uses this one

    if found.get("no"):
        _press(page, marker, "no")
    raise BlockedTestError(
        f"The website asked “{text}”. This test is not allowed to change data here, so the tool answered "
        f"“{found.get('no') or 'nothing'}” and stopped."
    )
