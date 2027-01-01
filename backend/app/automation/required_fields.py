"""After Save, the website says "The role field is required.": fill in what it asks for and save once more.

The AI writes a "create" test from the fields it was shown, and may leave out a required list or a password.
The website then refuses the form, which is right: the test was incomplete, the website has no bug. So the tool
does what a tester would do: it fills in the fields the website names, saves again and says so in the report.
Only in a test that is meant to save, never in one about a refused form ("leave the name empty"), and only once.
"""
import re
import secrets
from typing import Any

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

# "The role field is required.", "The Location is required.", "Password is required", "Please select a counter"
_REQUIRED_RE = re.compile(
    r"^\s*(?:the\s+)?(?P<a>[\w ./-]{2,40}?)(?:\s+field)?\s+(?:is|are)\s+required\b|^\s*please\s+(?:select|choose|enter)\s+(?:an?\s+|the\s+)?(?P<b>[\w ./-]{2,40}?)\W*$",
    re.I,
)
# Tests about a refused form expect these messages; their empty field is the point of the test.
EXPECTS_REFUSAL_RE = re.compile(
    r"invalid|empty|blank|without|missing|reject|refuse|error|required|mandatory|validation|mismatch|too (long|short)"
    r"|not (be )?(saved|accepted)|duplicate|wrong|unknown|incorrect|unregistered|non-?exist",
    re.I,
)
_SAVE_WORDS_RE = re.compile(r"\b(save|submit|create|add|update|register|confirm|apply)\b", re.I)

_FIELDS_JS = r"""(wanted) => {
  const norm = s => String(s || '').toLowerCase().replace(/_id\b/g, '').replace(/confi?r?mation|confirm/g, 'confirm')
    .replace(/[^a-z0-9]+/g, ' ').trim().replace(/s\b/g, '');
  const shown = el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const nearText = el => {
    const id = el.getAttribute('id');
    const forLabel = id ? document.querySelector(`label[for="${CSS.escape(id)}"]`) : null;
    let text = (forLabel || el.closest('label') || {}).innerText || '';
    for (let box = el.parentElement, n = 0; !text && box && n < 3; box = box.parentElement, n++) {
      const label = box.querySelector('label');
      if (label && !label.contains(el)) text = label.innerText;
    }
    return text;
  };
  const found = [];
  document.querySelectorAll('input, select, textarea').forEach((el, index) => {
    const type = (el.getAttribute('type') || el.tagName).toLowerCase();
    if (['hidden', 'checkbox', 'radio', 'file', 'submit', 'button', 'search'].includes(type)) return;
    if (el.closest('.swal2-container, nav, header')) return;
    // A list made nicer by a script (Tom Select, Choices) hides the real <select>; its box is shown instead.
    const box = el.tagName === 'SELECT' && !shown(el) ? el.parentElement : el;
    if (!box || !shown(box) || el.disabled) return;
    const keys = [el.name, el.id, nearText(el), el.placeholder, el.getAttribute('aria-label'),
      ...[...el.attributes].filter(a => /^(wire:model|x-model|v-model|ng-model|formcontrolname)/.test(a.name)).map(a => a.value)];
    const names = keys.map(norm).filter(Boolean);
    const hit = wanted.find(w => names.some(n => n === w || n.split(' ').includes(w) || (w.length > 3 && n.startsWith(w))));
    if (!hit) return;
    const empty = el.tagName === 'SELECT' ? ![...el.selectedOptions].some(o => o.value) : !el.value;
    if (!empty) return;
    el.setAttribute('data-wt-required', String(index));
    const options = el.tagName === 'SELECT'
      ? [...el.options].filter(o => o.value && !/^\s*(select|choose|--)/i.test(o.text)).map(o => ({value: o.value, text: o.text.trim()}))
      : [];
    found.push({marker: String(index), wanted: hit, tag: el.tagName.toLowerCase(), type, options,
                multiple: !!el.multiple, label: nearText(el).replace(/[*\s]+$/, '').trim() || hit});
  });
  return found;
}"""

_SET_SELECT_JS = """(el, value) => {
  [...el.options].forEach(o => { o.selected = o.value === value; });
  if (el.tomselect) el.tomselect.setValue(value);
  el.dispatchEvent(new Event('input', {bubbles: true}));
  el.dispatchEvent(new Event('change', {bubbles: true}));
}"""


def _name(text: str) -> str:
    """The field's name as the page script compares it: lower case, plain words, no plural s and no "_id"."""
    words = re.sub(r"[^a-z0-9]+", " ", re.sub(r"_id\b", "", text.lower())).split()
    words = [w for w in words if w not in ("the", "a", "an", "field", "fields", "please")]
    return " ".join(re.sub(r"s$", "", w) for w in words)


def asked_for(messages: list[str]) -> list[str]:
    """The fields the website says are required, by name ("role", "counter", "location")."""
    names: list[str] = []
    for message in messages:
        for line in re.split(r"[\n.]+(?=\s*[A-Z]|\s*$)", str(message)):
            match = _REQUIRED_RE.search(line)
            if match:
                name = _name(match.group("a") or match.group("b") or "")
                if name and name not in names:
                    names.append(name)
    return names


def is_save_click(step: dict[str, Any]) -> bool:
    words = " ".join(str(step.get(k) or "") for k in ("target_description", "text", "name", "accessible_name", "selector"))
    return bool(_SAVE_WORDS_RE.search(words) or "submit" in words.lower())


def should_complete(step: dict[str, Any], ctx: dict[str, Any]) -> bool:
    return (
        bool(ctx.get("may_change_data"))
        and not ctx.get("expects_refusal")
        and not ctx.get("completed_form")
        and is_save_click(step)
    )


def complete_required_fields(page: Page, ctx: dict[str, Any]) -> list[str]:
    """Fill in the empty fields that the website's messages name. Returns what was filled, for the note."""
    wanted = asked_for(ctx.get("page_messages") or [])
    if not wanted:
        return []
    try:
        fields = page.evaluate(_FIELDS_JS, wanted)
    except PlaywrightError:
        return []
    password = None
    done: list[str] = []
    for field in fields if isinstance(fields, list) else []:
        element = page.locator(f'[data-wt-required="{field["marker"]}"]').first
        label = field["label"]
        try:
            if field["tag"] == "select":
                if not field["options"]:
                    continue
                choice = field["options"][0]
                try:
                    element.select_option(choice["value"], timeout=2000)
                except PlaywrightError:
                    element.evaluate(_SET_SELECT_JS, choice["value"])  # a hidden list behind a script's box
                done.append(f"{label}: “{choice['text']}”")
            elif field["type"] == "password":
                # Made up for this test only, the same in "Confirm password"; never shown in the report.
                password = password or f"Qa!{secrets.token_urlsafe(9)}7"
                element.fill(password, timeout=2000)
                done.append(f"{label}: a made-up password")
            elif field["type"] == "email":
                continue  # an address must be one the team can receive mail at: left to the test's author
            else:
                value = "1" if field["type"] == "number" else f"QA {label}"[:40]
                element.fill(value, timeout=2000)
                done.append(f"{label}: “{value}”")
        except PlaywrightError:
            continue
    return done
