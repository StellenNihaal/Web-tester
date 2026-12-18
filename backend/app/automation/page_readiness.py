"""Waiting until a page reacts to clicks and typing, not only until it is visible."""
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

# React, Next.js, Vue and Nuxt can send a finished-looking page before their code runs. Until then a form
# ignores its own code: submitting it reloads the page with the typed values in the address.
_HAS_FRAMEWORK_JS = """() => !!document.querySelector(
    '#__next, script[src*="/_next/"], [data-reactroot], #___gatsby, #__nuxt, script[src*="/_nuxt/"], [data-server-rendered]'
)"""
_IS_CONNECTED_JS = """() => {
    const target = document.querySelector('form') || document.querySelector('input, button') || document.body;
    return !!target && Object.keys(target).some((key) => /^(__react|__v|_vei)/.test(key));
}"""


def wait_until_interactive(page: Page, timeout_ms: int = 8000) -> None:
    """Wait until the framework that built the page has taken over its form. Never fails: other pages go on at once."""
    try:
        if page.evaluate(_HAS_FRAMEWORK_JS):
            page.wait_for_function(_IS_CONNECTED_JS, timeout=timeout_ms)
    except PlaywrightError:  # too slow, or the page moved on by itself
        pass
