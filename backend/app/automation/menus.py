"""A button the test wants is in a closed menu ("Sign out" under the profile picture): open the menu first.

A user opens the menu without thinking about it; the AI often leaves that step out. The menu's own button is
found from the closed box: the button that switches it (Alpine `x-show="dropdownOpen"` and
`@click="dropdownOpen = !dropdownOpen"`), one marked as a menu button (aria-haspopup, aria-expanded,
data-bs-toggle="dropdown"), or the only visible button right next to the box.
"""
from typing import Any

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Locator, Page

_OPENER_JS = r"""(el) => {
  const shown = e => { const s = getComputedStyle(e); const r = e.getBoundingClientRect();
                       return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 0 && r.height > 0; };
  let box = el;
  while (box && box !== document.body && getComputedStyle(box).display !== 'none' && !box.hidden) box = box.parentElement;
  if (!box || box === document.body) return null;
  const switchName = ((box.getAttribute('x-show') || box.getAttribute('x-if') || '').match(/[A-Za-z_$][\w$]*/) || [])[0];
  const clickable = 'button, a, [role="button"], [tabindex], [x-on\\:click], [\\@click]';
  const isOpener = c => {
    if (box.contains(c) || !shown(c)) return false;
    if (switchName && [...c.attributes].some(a => /^(@click|x-on:click)/.test(a.name) && a.value.includes(switchName))) return true;
    return c.matches('[aria-haspopup], [aria-expanded="false"], [data-bs-toggle="dropdown"], [data-toggle="dropdown"]');
  };
  for (let scope = box.parentElement, n = 0; scope && n < 4; scope = scope.parentElement, n++) {
    const candidates = [...scope.querySelectorAll(clickable)].filter(isOpener);
    if (candidates.length === 1) { candidates[0].setAttribute('data-wt-opener', '1'); return (candidates[0].innerText || candidates[0].getAttribute('aria-label') || '').trim().slice(0, 60); }
    if (candidates.length > 1) return null;  // not clear which one
    const beside = [...scope.children].filter(c => c !== box && !c.contains(box) && shown(c) && (c.matches(clickable) || c.querySelector(clickable)));
    if (n === 0 && beside.length === 1) {
      const opener = beside[0].matches(clickable) ? beside[0] : beside[0].querySelector(clickable);
      opener.setAttribute('data-wt-opener', '1');
      return (opener.innerText || opener.getAttribute('aria-label') || '').trim().slice(0, 60);
    }
  }
  return null;
}"""


def open_menu_for(page: Page, element: Locator) -> str | None:
    """Open the closed menu that holds `element`. Returns the name of the menu's button, "" when it has none,
    or None when the element is not in a menu or the menu did not open."""
    try:
        page.evaluate("() => document.querySelectorAll('[data-wt-opener]').forEach(e => e.removeAttribute('data-wt-opener'))")
        name = element.evaluate(_OPENER_JS)
        if name is None:
            return None
        page.locator("[data-wt-opener]").first.click(timeout=3000)
        element.wait_for(state="visible", timeout=2000)
    except PlaywrightError:
        return None
    return str(name)


def menu_note(name: str | None, wanted: Any) -> str:
    opener = f"“{name}”" if name else "its menu button"
    return f"The {wanted} is in a menu that was closed, so the tool opened the menu with {opener} first."
