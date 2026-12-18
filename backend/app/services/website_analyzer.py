import logging
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl, urldefrag, urlencode, urljoin, urlparse, urlunparse

from playwright.sync_api import Page

from app.schemas.auto_signup import SignupFieldSchema, SignupFormSchema, SignupSemanticType

logger = logging.getLogger(__name__)

_TRACKING_PARAM_PREFIXES = ("utm_",)
_TRACKING_PARAMS = frozenset({"fbclid", "gclid", "mc_cid", "mc_eid", "_ga", "_gl"})


@dataclass
class AnalyzedPage:
    """Structured DOM & metadata snapshot of a discovered page."""

    url: str
    route_path: str
    title: str | None
    http_status: int | None
    requires_auth: bool
    interactive_elements: dict[str, Any]
    navigation_links: list[str]
    canonical_url: str | None = None
    external_links: list[str] = field(default_factory=list)


def normalize_link(
    base_url: str,
    href: str,
    *,
    preserve_hash_routes: bool = True,
    strip_tracking_params: bool = True,
) -> str | None:
    """Resolve and normalize a URL against base_url; return None for non-HTTP links."""
    raw = href.strip()
    if not raw or raw.startswith(("mailto:", "tel:", "javascript:", "data:", "blob:")):
        return None
    if raw.startswith("#"):
        if preserve_hash_routes and (raw.startswith("#/") or raw.startswith("#!/")):
            joined = urljoin(base_url, raw)
        else:
            return None
    else:
        joined = urljoin(base_url, raw)

    # Preserve hash-based SPA routes (#/path or #!/path), strip ordinary anchor fragments
    parsed_raw = urlparse(joined)
    if preserve_hash_routes and (
        parsed_raw.fragment.startswith("/") or parsed_raw.fragment.startswith("!/")
    ):
        clean_url = joined
    else:
        clean_url, _ = urldefrag(joined)

    parsed = urlparse(clean_url)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"} or not parsed.hostname:
        return None

    host = parsed.hostname.lower()
    port = parsed.port
    if (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        netloc = host
    elif port:
        netloc = f"{host}:{port}"
    else:
        netloc = host

    path = parsed.path or "/"
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")

    query_pairs = parse_qsl(parsed.query, keep_blank_values=True)
    if strip_tracking_params and query_pairs:
        query_pairs = [
            (k, v)
            for k, v in query_pairs
            if k.lower() not in _TRACKING_PARAMS
            and not any(k.lower().startswith(p) for p in _TRACKING_PARAM_PREFIXES)
        ]
    query_pairs.sort(key=lambda item: (item[0], item[1]))
    normalized_query = urlencode(query_pairs, doseq=True)

    fragment = parsed.fragment if (preserve_hash_routes and (parsed.fragment.startswith("/") or parsed.fragment.startswith("!/"))) else ""
    return urlunparse((scheme, netloc, path, "", normalized_query, fragment))


_DOM_INSPECTION_SCRIPT = """
() => {
  // Their forms and buttons are not part of the website.
  const DEVELOPER_TOOLBARS = '.phpdebugbar, .phpdebugbar-openhandler, #djDebug, .sf-toolbar, .sf-minitoolbar, nextjs-portal';
  const roots = [document];
  let openShadowHosts = 0;
  let closedOrSkippedShadowNote = false;

  // Traverse open Shadow DOM roots safely (bounded)
  const queue = [document.documentElement];
  let visitedNodes = 0;
  while (queue.length > 0 && visitedNodes < 3000) {
    const node = queue.shift();
    visitedNodes += 1;
    if (!node) continue;
    if (node.shadowRoot) {
      openShadowHosts += 1;
      roots.push(node.shadowRoot);
      if (node.shadowRoot.children) {
        for (const ch of node.shadowRoot.children) queue.push(ch);
      }
    }
    if (node.children) {
      for (const ch of node.children) queue.push(ch);
    }
  }

  const queryAll = (selector) => {
    const out = [];
    for (const r of roots) {
      try {
        out.push(...Array.from(r.querySelectorAll(selector)));
      } catch (_) {}
    }
    return out.filter(el => !el.closest(DEVELOPER_TOOLBARS));
  };

  // A CSS selector that matches only this element, or null.
  const isUnique = (selector) => {
    try { return document.querySelectorAll(selector).length === 1; } catch (_) { return false; }
  };
  const uniqueSelector = (el) => {
    if (el.getRootNode() !== document) return null;
    const tag = el.tagName.toLowerCase();
    const stableId = (node) => {
      const id = node.getAttribute('id');
      return id && !/^(_[rR]_|_r|:r|radix-|headlessui-|mui-|react-)/.test(id) && isUnique(`#${CSS.escape(id)}`)
        ? `#${CSS.escape(id)}` : null;
    };
    const own = stableId(el);
    if (own) return own;
    for (const { name, value } of Array.from(el.attributes)) {
      if (!/^(data-test(-?id)?|data-cy|name|wire:(model|click|submit)[.\\w]*|x-model|ng-model|formcontrolname|aria-label|title|placeholder|href)$/.test(name)) continue;
      if (!value || value === '#' || /^\\s*javascript:/i.test(value) || value.length > 100 || /["\\\\\\n]/.test(value)) continue;
      const selector = `${tag}[${CSS.escape(name)}="${value}"]`;
      if (isUnique(selector)) return selector;
    }
    // Otherwise the shortest path that leads only to it, from the nearest element with an id if there is one.
    const path = [];
    for (let node = el; node && node !== document.documentElement && path.length < 12; node = node.parentElement) {
      const anchor = path.length ? stableId(node) : null;
      if (anchor || node === document.body) {
        path.unshift(anchor || 'body');
        break;
      }
      const siblings = Array.from(node.parentElement ? node.parentElement.children : []);
      const same = siblings.filter(s => s.tagName === node.tagName);
      path.unshift(node.tagName.toLowerCase() + (same.length > 1 ? `:nth-of-type(${same.indexOf(node) + 1})` : ''));
      if (path.length > 1 && isUnique(path.join(' > '))) break;
    }
    const selector = path.join(' > ');
    return isUnique(selector) ? selector : null;
  };
  // Which row of a table an element is in, counted from 1. Rows repeat the same controls for other records.
  const tableRow = (el) => {
    const row = el.closest('tbody tr, [role="rowgroup"] [role="row"]');
    return row && row.parentElement ? Array.from(row.parentElement.children).indexOf(row) + 1 : null;
  };
  // What an icon button or a field without a label is next to. Never the content of a table row: that is people's data.
  const textNearby = (el) => {
    if (tableRow(el)) return `in row ${tableRow(el)} of the table`;
    for (let node = el.parentElement, up = 0; node && up < 4; node = node.parentElement, up += 1) {
      let text = node.innerText || '';
      for (const list of node.querySelectorAll('select')) text = text.replace(list.innerText, ' ');
      text = text.replace(/\\S+@\\S+/g, '[email]').replace(/\\+?\\d[\\d\\s()-]{6,}\\d/g, '[number]').trim().replace(/\\s+/g, ' ');
      if (text) return text.slice(0, 80);
    }
    return null;
  };
  const inMenu = (el) => Boolean(el.closest('nav, header, aside, footer, [role="navigation"]'));

  const labelForElement = (el) => {
    const aria = el.getAttribute('aria-label');
    if (aria) return aria.trim().slice(0, 120);
    const id = el.getAttribute('id');
    if (id) {
      const lbl = document.querySelector(`label[for="${CSS.escape(id)}"]`);
      if (lbl) return (lbl.innerText || lbl.textContent || '').trim().slice(0, 120);
    }
    const parentLabel = el.closest('label');
    if (parentLabel) return (parentLabel.innerText || parentLabel.textContent || '').trim().slice(0, 120);
    return null;
  };

  const buildLocators = (el) => {
    const tid = el.getAttribute('data-testid') || el.getAttribute('data-test-id') || null;
    const id = el.getAttribute('id') || null;
    const aria = el.getAttribute('aria-label') || null;
    const name = el.getAttribute('name') || null;
    const placeholder = el.getAttribute('placeholder') || null;
    const candidates = [];
    if (tid) candidates.push({ strategy: 'test_id', value: tid });
    if (aria) candidates.push({ strategy: 'label', value: aria });
    if (placeholder) candidates.push({ strategy: 'placeholder', value: placeholder });
    if (id) candidates.push({ strategy: 'css', value: `#${id}` });
    if (name) candidates.push({ strategy: 'css', value: `${el.tagName.toLowerCase()}[name="${name}"]` });
    return candidates;
  };

  const links = [];
  for (const a of queryAll('a[href]')) {
    links.push({
      href: a.getAttribute('href') || '',
      text: (a.innerText || a.textContent || '').trim().slice(0, 120),
      in_nav: Boolean(a.closest('nav, header')),
      rel: a.getAttribute('rel') || null,
      source: 'anchor'
    });
  }
  for (const el of queryAll('[data-href], [data-url], [routerlink], [ng-reflect-router-link]')) {
    const href = el.getAttribute('data-href') || el.getAttribute('data-url') || el.getAttribute('routerlink') || el.getAttribute('ng-reflect-router-link') || '';
    if (href) {
      links.push({
        href,
        text: (el.innerText || el.textContent || '').trim().slice(0, 120),
        in_nav: Boolean(el.closest('nav, header')),
        rel: null,
        source: 'js_attribute'
      });
    }
  }

  const mapField = (el) => {
    const tag = el.tagName.toLowerCase();
    const field = {
      tag,
      type: (el.getAttribute('type') || (tag === 'textarea' ? 'textarea' : tag === 'select' ? 'select' : 'text')).toLowerCase(),
      name: el.getAttribute('name') || null,
      id: el.getAttribute('id') || null,
      label: labelForElement(el),
      placeholder: el.getAttribute('placeholder') || null,
      required: el.hasAttribute('required') || el.getAttribute('aria-required') === 'true',
      aria_label: el.getAttribute('aria-label') || null,
      visible: !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length),
      selector: uniqueSelector(el),
      in_menu: inMenu(el),
      table_row: tableRow(el),
      locators: buildLocators(el)
    };
    if (field.visible && !field.label && !field.placeholder) field.near_text = textNearby(el);
    if (tag === 'select') {
      field.options = Array.from(el.querySelectorAll('option')).slice(0, 25).map(o => ({
        value: o.getAttribute('value') || '',
        text: (o.innerText || o.textContent || '').trim().slice(0, 80)
      }));
    }
    return field;
  };

  const forms = queryAll('form').map((form, idx) => ({
    index: idx,
    id: form.getAttribute('id') || null,
    name: form.getAttribute('name') || null,
    action: form.getAttribute('action') || null,
    method: (form.getAttribute('method') || 'get').toLowerCase(),
    fields: Array.from(form.querySelectorAll('input, textarea, select')).map(mapField),
    submit_controls: Array.from(form.querySelectorAll('button[type="submit"], button:not([type]), input[type="submit"]')).map(b => ({
      text: (b.innerText || b.textContent || b.getAttribute('value') || '').trim().slice(0, 120),
      locators: buildLocators(b)
    }))
  }));

  const standaloneInputs = queryAll('input, textarea, select')
    .filter(el => !el.closest('form'))
    .map(mapField);

  const buttons = queryAll('button, [role="button"], input[type="submit"], input[type="button"], [onclick]')
    .map(btn => {
     const button = {
      tag: btn.tagName.toLowerCase(),
      type: btn.getAttribute('type') || null,
      role: btn.getAttribute('role') || (btn.tagName.toLowerCase() === 'button' ? 'button' : null),
      id: btn.getAttribute('id') || null,
      name: btn.getAttribute('name') || null,
      text: (btn.innerText || btn.textContent || btn.getAttribute('value') || '').trim().slice(0, 120),
      aria_label: btn.getAttribute('aria-label') || null,
      disabled: btn.hasAttribute('disabled') || btn.getAttribute('aria-disabled') === 'true',
      title: btn.getAttribute('title') || null,
      visible: !!(btn.offsetWidth || btn.offsetHeight || btn.getClientRects().length),
      selector: uniqueSelector(btn),
      in_menu: inMenu(btn),
      table_row: tableRow(btn),
      locators: buildLocators(btn)
     };
     if (button.visible && !button.text && !button.aria_label && !button.title) button.near_text = textNearby(btn);
     return button;
    });

  const otherInteractive = {
    dropdowns: queryAll('[aria-haspopup], .dropdown-toggle, select').length,
    tabs: queryAll('[role="tab"]').slice(0, 20).map(t => (t.innerText || t.textContent || '').trim().slice(0, 80)),
    accordions: queryAll('details, [aria-expanded]').length,
    modal_triggers: queryAll('[data-bs-toggle="modal"], [data-toggle="modal"], [aria-controls*="modal" i]').length,
    search_fields: queryAll('input[type="search"], [role="searchbox"]').length,
    nav_menus: queryAll('nav').length,
    pagination_controls: queryAll('[aria-label*="pagination" i], .pagination, a[rel="next"], button[aria-label*="next" i]').slice(0, 10).map(el => ({
      tag: el.tagName.toLowerCase(),
      text: (el.innerText || el.textContent || el.getAttribute('aria-label') || '').trim().slice(0, 80),
      href: el.getAttribute('href') || null
    }))
  };

  const hasPasswordInput = queryAll('input[type="password"]').length > 0;
  const hasCaptcha = queryAll('[class*="captcha" i], [id*="captcha" i], iframe[src*="recaptcha" i], iframe[src*="hcaptcha" i], iframe[src*="turnstile" i]').length > 0;
  const metaDescription = document.querySelector('meta[name="description"]')?.getAttribute('content') || null;
  const canonicalUrl = document.querySelector('link[rel="canonical"]')?.getAttribute('href') || null;

  return {
    title: document.title || null,
    meta_description: metaDescription,
    canonical_url: canonicalUrl,
    links,
    forms,
    standalone_inputs: standaloneInputs,
    buttons,
    other_interactive: otherInteractive,
    has_password_input: hasPasswordInput,
    has_captcha: hasCaptcha,
    shadow_dom: {
      open_shadow_hosts_inspected: openShadowHosts,
      closed_shadow_accessible: false
    }
  };
}
"""


def inspect_iframes(page: Page, main_origin: str) -> list[dict[str, Any]]:
    """Inspect same-origin frames safely and record cross-origin/inaccessible frames."""
    frame_reports: list[dict[str, Any]] = []
    for idx, frame in enumerate(page.frames):
        if frame == page.main_frame:
            continue
        f_url = frame.url or ""
        f_parsed = urlparse(f_url)
        f_origin = f"{f_parsed.scheme}://{f_parsed.netloc}" if f_parsed.netloc else ""
        if f_origin and main_origin and f_origin != main_origin:
            frame_reports.append(
                {
                    "index": idx,
                    "url": f_url,
                    "accessible": False,
                    "reason": "cross_origin_iframe",
                }
            )
            continue
        try:
            summary = frame.evaluate(
                """() => ({
                    title: document.title || null,
                    forms_count: document.querySelectorAll('form').length,
                    buttons_count: document.querySelectorAll('button, [role="button"]').length,
                    links_count: document.querySelectorAll('a[href]').length,
                    links: Array.from(document.querySelectorAll('a[href]'))
                        .map(a => a.getAttribute('href') || '')
                        .filter(Boolean)
                        .slice(0, 50)
                })"""
            )
            frame_links = summary.pop("links", []) if isinstance(summary, dict) else []
            frame_reports.append(
                {
                    "index": idx,
                    "url": f_url,
                    "accessible": True,
                    "summary": summary,
                    "links": frame_links,
                }
            )
        except Exception as exc:
            frame_reports.append(
                {
                    "index": idx,
                    "url": f_url,
                    "accessible": False,
                    "reason": str(exc)[:200],
                }
            )
    return frame_reports


def explore_infinite_scroll(
    page: Page,
    *,
    max_scrolls: int = 1,
    wait_ms: int = 350,
    no_growth_limit: int = 2,
    max_scroll_ms: int = 5000,
) -> dict[str, Any]:
    """Bounded incremental scrolling for lazy-loaded / infinite-scroll pages."""
    import time as _time

    scrolls_performed = 0
    no_growth_streak = 0
    initial_height = 0
    final_height = 0
    height_expr = (
        "() => Math.max(document.body ? document.body.scrollHeight : 0, "
        "document.documentElement ? document.documentElement.scrollHeight : 0)"
    )
    t_start = _time.monotonic()
    try:
        initial_height = int(page.evaluate(height_expr))
        prev_height = initial_height
        for _ in range(max_scrolls):
            if (_time.monotonic() - t_start) * 1000.0 >= max_scroll_ms:
                break
            page.evaluate(
                "() => window.scrollTo(0, Math.max(document.body ? document.body.scrollHeight : 0, "
                "document.documentElement ? document.documentElement.scrollHeight : 0))"
            )
            scrolls_performed += 1
            page.wait_for_timeout(wait_ms)
            curr_height = int(page.evaluate(height_expr))
            if curr_height <= prev_height:
                no_growth_streak += 1
                if no_growth_streak >= no_growth_limit:
                    break
            else:
                no_growth_streak = 0
                prev_height = curr_height
        final_height = int(page.evaluate(height_expr))
        if scrolls_performed > 0:
            page.evaluate("() => window.scrollTo(0, 0)")
    except Exception:
        pass
    return {
        "scrolls_performed": scrolls_performed,
        "initial_scroll_height": initial_height,
        "final_scroll_height": final_height,
        "grew": final_height > initial_height,
    }


def analyze_page(
    page: Page,
    http_status: int | None,
    *,
    max_scrolls: int = 2,
) -> AnalyzedPage:
    """Inspect the currently loaded Playwright page without submitting forms or mutating state."""
    scroll_info = explore_infinite_scroll(page, max_scrolls=max_scrolls) if max_scrolls > 0 else {
        "scrolls_performed": 0,
        "grew": False,
    }
    dom = page.evaluate(_DOM_INSPECTION_SCRIPT)
    current_url = normalize_link(page.url, page.url) or page.url
    parsed = urlparse(current_url)
    origin = f"{parsed.scheme}://{parsed.netloc}" if parsed.netloc else ""
    route_path = parsed.path or "/"
    if parsed.query:
        route_path = f"{route_path}?{parsed.query}"
    if parsed.fragment and (parsed.fragment.startswith("/") or parsed.fragment.startswith("!/")):
        route_path = f"{route_path}#{parsed.fragment}"

    internal_links: list[str] = []
    external_links: list[str] = []
    seen_links: set[str] = set()
    for link in dom.get("links", []):
        normalized = normalize_link(current_url, link.get("href", ""))
        if not normalized or normalized in seen_links:
            continue
        seen_links.add(normalized)
        link_host = (urlparse(normalized).hostname or "").lower()
        if link_host == (parsed.hostname or "").lower():
            internal_links.append(normalized)
        else:
            external_links.append(normalized)

    canonical_raw = dom.get("canonical_url")
    canonical_url = normalize_link(current_url, canonical_raw) if canonical_raw else None
    iframes = inspect_iframes(page, origin)
    for frame_info in iframes:
        if not frame_info.get("accessible"):
            continue
        frame_base = frame_info.get("url") or current_url
        for raw_href in frame_info.pop("links", []):
            normalized = normalize_link(frame_base, str(raw_href))
            if not normalized or normalized in seen_links:
                continue
            seen_links.add(normalized)
            link_host = (urlparse(normalized).hostname or "").lower()
            if link_host == (parsed.hostname or "").lower():
                internal_links.append(normalized)
            else:
                external_links.append(normalized)

    requires_auth = bool(
        dom.get("has_password_input")
        or (http_status in (401, 403))
        or ("login" in route_path.lower())
        or ("signin" in route_path.lower())
    )

    interactive_elements = {
        "meta_description": dom.get("meta_description"),
        "canonical_url": canonical_url,
        "forms": dom.get("forms", []),
        "standalone_inputs": dom.get("standalone_inputs", []),
        "buttons": dom.get("buttons", []),
        "other_interactive": dom.get("other_interactive", {}),
        "iframes": iframes,
        "shadow_dom": dom.get("shadow_dom", {}),
        "infinite_scroll": scroll_info,
        "has_captcha": bool(dom.get("has_captcha")),
        "external_links": external_links[:100],
        "link_count": len(internal_links),
        "external_link_count": len(external_links),
    }

    return AnalyzedPage(
        url=current_url,
        route_path=route_path,
        title=dom.get("title"),
        http_status=http_status,
        requires_auth=requires_auth,
        interactive_elements=interactive_elements,
        navigation_links=internal_links,
        canonical_url=canonical_url,
        external_links=external_links,
    )


def password_form(page: Any) -> dict[str, Any] | None:
    """The login or sign-up form on a page that visitors can open, if it has one."""
    elements = page.interactive_elements if isinstance(page.interactive_elements, dict) else {}
    if elements.get("access") == "authenticated":  # for example a change-password form
        return None
    for form in elements.get("forms") or []:
        if any(isinstance(f, dict) and f.get("type") == "password" for f in form.get("fields") or []):
            return form
    return None


_SIGNUP_DOM_INSPECTION_SCRIPT = """
() => {
  const roots = [document];
  const queue = [document.documentElement];
  let visited = 0;
  while (queue.length > 0 && visited < 3000) {
    const node = queue.shift();
    visited += 1;
    if (!node) continue;
    if (node.shadowRoot) {
      roots.push(node.shadowRoot);
      if (node.shadowRoot.children) {
        for (const ch of node.shadowRoot.children) queue.push(ch);
      }
    }
    if (node.children) {
      for (const ch of node.children) queue.push(ch);
    }
  }

  const queryAll = (selector) => {
    const out = [];
    for (const r of roots) {
      try {
        out.push(...Array.from(r.querySelectorAll(selector)));
      } catch (_) {}
    }
    return out;
  };

  const labelForElement = (el) => {
    const aria = el.getAttribute('aria-label');
    if (aria) return aria.trim().slice(0, 160);
    const labelledBy = el.getAttribute('aria-labelledby');
    if (labelledBy) {
      const text = labelledBy.split(/\\s+/).map((id) => {
        const ref = document.getElementById(id);
        return ref ? (ref.innerText || ref.textContent || '').trim() : '';
      }).filter(Boolean).join(' ').trim();
      if (text) return text.slice(0, 160);
    }
    const id = el.getAttribute('id');
    if (id) {
      const lbl = document.querySelector(`label[for="${CSS.escape(id)}"]`);
      if (lbl) return (lbl.innerText || lbl.textContent || '').trim().slice(0, 160);
    }
    const parentLabel = el.closest('label');
    if (parentLabel) return (parentLabel.innerText || parentLabel.textContent || '').trim().slice(0, 160);
    return null;
  };

  const buildLocators = (el) => {
    const tid = el.getAttribute('data-testid') || el.getAttribute('data-test-id') || null;
    const aria = el.getAttribute('aria-label') || null;
    const name = el.getAttribute('name') || null;
    const placeholder = el.getAttribute('placeholder') || null;
    const id = el.getAttribute('id') || null;
    const role = el.getAttribute('role') || null;
    const candidates = [];
    if (tid) candidates.push({ strategy: 'test_id', value: tid });
    if (role && aria) candidates.push({ strategy: 'role', value: `${role}:${aria}` });
    if (aria) candidates.push({ strategy: 'label', value: aria });
    if (placeholder) candidates.push({ strategy: 'placeholder', value: placeholder });
    if (id) candidates.push({ strategy: 'css', value: `#${id}` });
    if (name) candidates.push({ strategy: 'css', value: `${el.tagName.toLowerCase()}[name="${name}"]` });
    return candidates;
  };

  const isVisible = (el) => {
    const tag = (el.tagName || '').toLowerCase();
    const type = (el.getAttribute('type') || '').toLowerCase();
    if (type === 'hidden' || el.hasAttribute('hidden')) return false;
    const style = window.getComputedStyle ? window.getComputedStyle(el) : null;
    if (style && (style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity || '1') === 0)) {
      return false;
    }
    return !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  };

  const extractValidationAttrs = (el) => {
    const attrs = {};
    for (const key of ['minlength', 'maxlength', 'pattern', 'min', 'max', 'autocomplete', 'inputmode', 'step']) {
      const v = el.getAttribute(key);
      if (v !== null && v !== '') attrs[key] = v;
    }
    if (el.hasAttribute('required') || el.getAttribute('aria-required') === 'true') {
      attrs.required = true;
    }
    return attrs;
  };

  const extractControl = (el) => {
    const tag = (el.tagName || '').toLowerCase();
    const role = (el.getAttribute('role') || '').toLowerCase();
    let fieldType = (el.getAttribute('type') || '').toLowerCase();
    if (!fieldType) {
      if (tag === 'textarea') fieldType = 'textarea';
      else if (tag === 'select') fieldType = 'select';
      else if (role === 'combobox') fieldType = 'combobox';
      else if (role === 'listbox') fieldType = 'listbox';
      else if (role === 'checkbox') fieldType = 'checkbox';
      else if (role === 'radio') fieldType = 'radio';
      else fieldType = 'text';
    }

    let options = [];
    if (tag === 'select') {
      options = Array.from(el.querySelectorAll('option')).slice(0, 40).map((o) => ({
        value: o.getAttribute('value') ?? '',
        text: (o.innerText || o.textContent || '').trim().slice(0, 100),
      }));
    } else if (role === 'combobox' || role === 'listbox') {
      const ctrlId = el.getAttribute('aria-controls') || el.getAttribute('aria-owns');
      const listRoot = (ctrlId && document.getElementById(ctrlId)) || el.parentElement;
      if (listRoot) {
        options = Array.from(listRoot.querySelectorAll('[role="option"]')).slice(0, 40).map((o) => ({
          value: o.getAttribute('data-value') || o.getAttribute('value') || (o.innerText || o.textContent || '').trim(),
          text: (o.innerText || o.textContent || '').trim().slice(0, 100),
        }));
      }
    }

    const enabled = !(el.hasAttribute('disabled') || el.getAttribute('aria-disabled') === 'true');
    const groupContainer = el.closest('[role="radiogroup"], [role="group"], fieldset');
    const groupName = el.getAttribute('name') || (groupContainer ? (groupContainer.getAttribute('aria-label') || groupContainer.getAttribute('id') || null) : null);

    return {
      tag,
      field_type: fieldType,
      name: el.getAttribute('name') || null,
      id: el.getAttribute('id') || null,
      label: labelForElement(el),
      placeholder: el.getAttribute('placeholder') || null,
      aria_label: el.getAttribute('aria-label') || null,
      role: role || null,
      value: el.value !== undefined ? String(el.value || '') : '',
      required: el.hasAttribute('required') || el.getAttribute('aria-required') === 'true',
      visible: isVisible(el),
      enabled,
      options,
      validation_attributes: extractValidationAttrs(el),
      locators: buildLocators(el),
      group_name: groupName,
    };
  };

  const controlSelector = 'input, textarea, select, [role="combobox"], [role="listbox"], [role="checkbox"], [role="radio"]';
  const formEls = queryAll('form');
  const forms = [];

  const collectControls = (container) => {
    const raw = Array.from(container.querySelectorAll(controlSelector)).filter((el) => {
      const t = (el.getAttribute('type') || '').toLowerCase();
      return t !== 'submit' && t !== 'button' && t !== 'reset' && t !== 'image';
    });
    const out = [];
    const groupedRadioCheck = new Map();
    for (const el of raw) {
      const ctrl = extractControl(el);
      if ((ctrl.field_type === 'radio' || ctrl.field_type === 'checkbox') && ctrl.name) {
        const sameNameCount = raw.filter((x) => (x.getAttribute('name') || '') === ctrl.name && (x.getAttribute('type') || '').toLowerCase() === ctrl.field_type).length;
        if (sameNameCount > 1) {
          const gKey = `${ctrl.field_type}:${ctrl.name}`;
          if (!groupedRadioCheck.has(gKey)) {
            const grouped = { ...ctrl, options: [] };
            groupedRadioCheck.set(gKey, grouped);
            out.push(grouped);
          }
          groupedRadioCheck.get(gKey).options.push({
            value: ctrl.value || el.getAttribute('value') || '',
            text: ctrl.label || ctrl.value || '',
          });
          continue;
        }
      }
      out.push(ctrl);
    }
    return out;
  };

  const mapButton = (b) => ({
    tag: (b.tagName || '').toLowerCase(),
    type: b.getAttribute('type') || null,
    id: b.getAttribute('id') || null,
    name: b.getAttribute('name') || null,
    text: (b.innerText || b.textContent || b.getAttribute('value') || '').trim().slice(0, 120),
    aria_label: b.getAttribute('aria-label') || null,
    disabled: b.hasAttribute('disabled') || b.getAttribute('aria-disabled') === 'true',
    visible: isVisible(b),
    locators: buildLocators(b),
  });

  if (formEls.length > 0) {
    formEls.forEach((form, idx) => {
      const btns = Array.from(form.querySelectorAll('button, [role="button"], input[type="submit"], input[type="button"]')).map(mapButton);
      forms.push({
        index: idx,
        id: form.getAttribute('id') || null,
        action: form.getAttribute('action') || null,
        method: (form.getAttribute('method') || 'get').toLowerCase(),
        fields: collectControls(form),
        buttons: btns,
      });
    });
  } else {
    const standalone = collectControls(document);
    const btns = queryAll('button, [role="button"], input[type="submit"], input[type="button"]').map(mapButton);
    if (standalone.length > 0 || btns.length > 0) {
      forms.push({
        index: 0,
        id: null,
        action: null,
        method: 'get',
        fields: standalone,
        buttons: btns,
      });
    }
  }

  const captchaIndicators = [];
  for (const el of queryAll('[class*="captcha" i], [id*="captcha" i], iframe[src*="recaptcha" i], iframe[src*="hcaptcha" i], iframe[src*="turnstile" i], [data-sitekey]')) {
    if (!isVisible(el)) continue;
    const sig = el.getAttribute('src') || el.getAttribute('id') || el.getAttribute('class') || el.tagName;
    if (sig) captchaIndicators.push(String(sig).slice(0, 120));
  }

  const otpIndicators = [];
  for (const el of queryAll('input[autocomplete="one-time-code"], input[name*="otp" i], input[id*="otp" i], input[placeholder*="otp" i], input[placeholder*="verification code" i], input[aria-label*="verification code" i]')) {
    if (!isVisible(el)) continue;
    const sig = el.getAttribute('name') || el.getAttribute('id') || el.getAttribute('placeholder') || 'otp';
    if (sig) otpIndicators.push(String(sig).slice(0, 120));
  }
  const bodyText = (document.body ? (document.body.innerText || '') : '').toLowerCase();
  if (/(enter|verify).{0,25}(otp|one-time|verification code|2fa|mfa)/.test(bodyText)) {
    otpIndicators.push('page_text_otp_prompt');
  }

  const stepMatch = bodyText.match(/step\\s+(\\d+)\\s+(?:of|\\/)\\s*(\\d+)/i);
  const detectedStep = stepMatch ? parseInt(stepMatch[1], 10) : 1;
  const detectedTotalSteps = stepMatch ? parseInt(stepMatch[2], 10) : 1;

  return {
    title: document.title || null,
    forms,
    captcha_indicators: Array.from(new Set(captchaIndicators)),
    otp_indicators: Array.from(new Set(otpIndicators)),
    detected_step: detectedStep,
    detected_total_steps: detectedTotalSteps,
  };
}
"""


def classify_signup_field(field_data: dict[str, Any]) -> SignupSemanticType:
    """Classify a discovered signup control using type, autocomplete, labels, names, IDs, and placeholders."""
    ftype = str(field_data.get("field_type") or "").lower()
    val_attrs = field_data.get("validation_attributes") or {}
    autocomplete = str(val_attrs.get("autocomplete") or "").lower()
    combined = " ".join(
        str(part or "").lower()
        for part in (
            field_data.get("name"),
            field_data.get("id"),
            field_data.get("label"),
            field_data.get("placeholder"),
            field_data.get("aria_label"),
            field_data.get("group_name"),
        )
    )

    if "captcha" in combined or "recaptcha" in combined or "hcaptcha" in combined or "turnstile" in combined:
        return "captcha"
    if autocomplete == "one-time-code" or any(k in combined for k in ("otp", "one-time", "one time", "verification code", "verify code", "2fa", "mfa")):
        return "otp"
    if ftype == "checkbox" and any(k in combined for k in ("terms", "condition", "privacy", "policy", "agree", "consent", "tos")):
        return "terms_and_conditions"
    if ftype == "password" or autocomplete in ("new-password", "current-password") or "password" in combined or "passcode" in combined:
        if any(k in combined for k in ("confirm", "retype", "re-enter", "repeat", "verify_password", "password_confirmation", "cpassword")):
            return "confirm_password"
        return "password"
    if ftype == "email" or autocomplete == "email" or any(k in combined for k in ("email", "e-mail")):
        return "email"
    if ftype == "tel" or autocomplete == "tel" or any(k in combined for k in ("phone", "mobile", "telephone", "contact number")):
        return "phone"
    if autocomplete == "given-name" or any(k in combined for k in ("first_name", "firstname", "first name", "given name", "fname")):
        return "first_name"
    if autocomplete == "family-name" or any(k in combined for k in ("last_name", "lastname", "last name", "surname", "family name", "lname")):
        return "last_name"
    if autocomplete == "username" or any(k in combined for k in ("username", "user_name", "user name")):
        return "username"
    if autocomplete == "organization" or any(k in combined for k in ("organization", "organisation", "company", "workspace", "business")):
        return "organization"
    if any(k in combined for k in ("tenant", "subdomain", "slug", "portal")):
        return "tenant"
    if autocomplete == "name" or any(k in combined for k in ("full_name", "fullname", "full name", "your name")) or re.search(r"\bname\b", combined):
        return "name"
    return "unknown"


def _pick_signup_form(forms: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not forms:
        return None
    if len(forms) == 1:
        return forms[0]

    def _score(form: dict[str, Any]) -> int:
        fields = form.get("fields") or []
        score = len(fields)
        for f in fields:
            sem = classify_signup_field(f)
            if sem in ("email", "password", "confirm_password", "terms_and_conditions"):
                score += 5
        btn_text = " ".join(str(b.get("text") or "").lower() for b in (form.get("buttons") or []))
        if any(w in btn_text for w in ("sign up", "signup", "register", "create account", "next", "continue")):
            score += 8
        return score

    return max(forms, key=_score)


def _is_next_step_button(btn: dict[str, Any]) -> bool:
    txt = f"{btn.get('text') or ''} {btn.get('aria_label') or ''}".strip().lower()
    if not txt or not btn.get("visible", True):
        return False
    if any(w in txt for w in ("sign up", "signup", "register", "create account", "complete")):
        return False
    return any(w in txt for w in ("next", "continue", "proceed", "step"))


def _is_submit_button(btn: dict[str, Any]) -> bool:
    txt = f"{btn.get('text') or ''} {btn.get('aria_label') or ''}".strip().lower()
    if not btn.get("visible", True):
        return False
    if _is_next_step_button(btn):
        return False
    if btn.get("type") == "submit":
        return True
    return any(w in txt for w in ("sign up", "signup", "register", "create account", "submit", "join", "get started"))


def _field_identity_key(f: dict[str, Any]) -> tuple[Any, ...]:
    return (f.get("field_type"), f.get("name"), f.get("id"), f.get("label"), f.get("placeholder"))


def _to_signup_field_schema(
    f: dict[str, Any],
    *,
    step_number: int = 1,
    conditional: bool = False,
) -> SignupFieldSchema:
    return SignupFieldSchema(
        name=f.get("name") or f.get("id"),
        field_type=str(f.get("field_type") or "text"),
        label=f.get("label"),
        placeholder=f.get("placeholder"),
        required=bool(f.get("required", False)),
        visible=bool(f.get("visible", True)),
        enabled=bool(f.get("enabled", True)),
        options=list(f.get("options") or []),
        validation_attributes=dict(f.get("validation_attributes") or {}),
        locators=list(f.get("locators") or []),
        semantic_type=classify_signup_field(f),
        step_number=step_number,
        conditional=conditional,
        group_name=f.get("group_name"),
    )


def _probe_conditional_fields(
    page: Page,
    base_fields: list[dict[str, Any]],
    *,
    max_probes: int = 8,
) -> list[dict[str, Any]]:
    """Safely probe visible select/combobox/checkbox/radio triggers to detect conditional fields."""
    visible_keys = {_field_identity_key(f) for f in base_fields if f.get("visible")}
    discovered_conditional: list[dict[str, Any]] = []
    seen_new_keys: set[tuple[Any, ...]] = set()
    probes = 0

    for f in base_fields:
        if probes >= max_probes:
            break
        if not f.get("visible") or not f.get("enabled", True):
            continue
        ftype = str(f.get("field_type") or "").lower()
        locs = f.get("locators") or []
        css = next((loc["value"] for loc in locs if loc.get("strategy") == "css"), None)
        if not css:
            continue

        if ftype == "select":
            opts = [o for o in (f.get("options") or []) if o.get("value")]
            for opt in opts[:3]:
                if probes >= max_probes:
                    break
                probes += 1
                try:
                    page.locator(css).first.select_option(str(opt["value"]), timeout=1500)
                    page.wait_for_timeout(150)
                    after = page.evaluate(_SIGNUP_DOM_INSPECTION_SCRIPT)
                    after_form = _pick_signup_form(after.get("forms") or [])
                    for af in (after_form or {}).get("fields", []):
                        key = _field_identity_key(af)
                        if af.get("visible") and key not in visible_keys and key not in seen_new_keys:
                            seen_new_keys.add(key)
                            discovered_conditional.append(af)
                except Exception:
                    continue
        elif ftype in ("checkbox", "radio") and classify_signup_field(f) != "terms_and_conditions":
            probes += 1
            try:
                loc = page.locator(css).first
                if ftype == "checkbox":
                    loc.check(timeout=1500)
                else:
                    loc.click(timeout=1500)
                page.wait_for_timeout(150)
                after = page.evaluate(_SIGNUP_DOM_INSPECTION_SCRIPT)
                after_form = _pick_signup_form(after.get("forms") or [])
                for af in (after_form or {}).get("fields", []):
                    key = _field_identity_key(af)
                    if af.get("visible") and key not in visible_keys and key not in seen_new_keys:
                        seen_new_keys.add(key)
                        discovered_conditional.append(af)
            except Exception:
                continue
        elif ftype == "combobox":
            probes += 1
            try:
                page.locator(css).first.click(timeout=1500)
                page.wait_for_timeout(150)
                after = page.evaluate(_SIGNUP_DOM_INSPECTION_SCRIPT)
                after_form = _pick_signup_form(after.get("forms") or [])
                for af in (after_form or {}).get("fields", []):
                    key = _field_identity_key(af)
                    if af.get("visible") and key not in visible_keys and key not in seen_new_keys:
                        seen_new_keys.add(key)
                        discovered_conditional.append(af)
            except Exception:
                continue

    return discovered_conditional


def _fill_preview_for_next_step(page: Page, step_fields: list[dict[str, Any]]) -> None:
    """Populate only visible required fields with non-submitting synthetic preview values to advance a multi-step Next button."""
    for f in step_fields:
        if not f.get("visible") or not f.get("enabled", True) or not f.get("required"):
            continue
        locs = f.get("locators") or []
        css = next((loc["value"] for loc in locs if loc.get("strategy") == "css"), None)
        if not css:
            continue
        ftype = str(f.get("field_type") or "").lower()
        sem = classify_signup_field(f)
        try:
            loc = page.locator(css).first
            if ftype == "checkbox":
                loc.check(timeout=1500)
            elif ftype == "select":
                opts = [o for o in (f.get("options") or []) if o.get("value")]
                if opts:
                    loc.select_option(str(opts[0]["value"]), timeout=1500)
            elif ftype not in ("radio", "hidden"):
                if sem == "email":
                    loc.fill("qa.discovery@example.test", timeout=1500)
                elif sem in ("password", "confirm_password"):
                    loc.fill("DiscoveryPreview!99", timeout=1500)
                elif sem == "phone":
                    loc.fill("5550100199", timeout=1500)
                else:
                    loc.fill("DiscoveryPreview", timeout=1500)
        except Exception:
            continue


def discover_signup_form(
    page: Page,
    *,
    max_steps: int = 5,
    probe_dynamic: bool = True,
) -> SignupFormSchema:
    """Discover single-step or multi-step signup form schema safely without submitting the signup."""
    warnings: list[str] = []
    all_fields: list[SignupFieldSchema] = []
    seen_step_field_keys: set[tuple[Any, ...]] = set()
    all_captcha: list[str] = []
    all_otp: list[str] = []
    form_id: str | None = None
    form_action: str | None = None
    http_method = "get"
    submit_button: dict[str, Any] | None = None
    total_steps = 1

    for step_idx in range(1, max_steps + 1):
        dom = page.evaluate(_SIGNUP_DOM_INSPECTION_SCRIPT)
        for c in dom.get("captcha_indicators") or []:
            if c not in all_captcha:
                all_captcha.append(c)
        for o in dom.get("otp_indicators") or []:
            if o not in all_otp:
                all_otp.append(o)

        picked = _pick_signup_form(dom.get("forms") or [])
        if picked is None:
            if step_idx == 1:
                warnings.append("No signup form or interactive form controls detected on page.")
            break

        if step_idx == 1:
            form_id = picked.get("id")
            form_action = picked.get("action")
            http_method = str(picked.get("method") or "get").lower()

        raw_fields = list(picked.get("fields") or [])
        step_new_count = 0
        for f in raw_fields:
            # Record visible fields for the active step, plus native type="hidden" inputs on step 1;
            # hidden DOM fields from future wizard steps will be recorded when their step becomes visible.
            if not f.get("visible") and not (step_idx == 1 and str(f.get("field_type") or "").lower() == "hidden"):
                continue
            key = _field_identity_key(f)
            if key not in seen_step_field_keys:
                seen_step_field_keys.add(key)
                all_fields.append(_to_signup_field_schema(f, step_number=step_idx, conditional=False))
                step_new_count += 1

        if probe_dynamic and raw_fields:
            cond_fields = _probe_conditional_fields(page, raw_fields)
            for cf in cond_fields:
                key = _field_identity_key(cf)
                if key not in seen_step_field_keys:
                    seen_step_field_keys.add(key)
                    all_fields.append(_to_signup_field_schema(cf, step_number=step_idx, conditional=True))
                    step_new_count += 1

        buttons = picked.get("buttons") or []
        sub_btn = next((b for b in buttons if _is_submit_button(b)), None)
        if sub_btn is not None:
            submit_button = sub_btn

        total_steps = max(total_steps, step_idx, int(dom.get("detected_total_steps") or 1))

        if all_captcha or all_otp:
            if all_captcha:
                warnings.append("CAPTCHA indicator detected; discovery stopped before submission/bypass.")
            if all_otp:
                warnings.append("OTP verification indicator detected; discovery recorded OTP step without bypass.")
            break

        next_btn = next((b for b in buttons if _is_next_step_button(b)), None)
        if next_btn is None or step_idx >= max_steps:
            break

        # Advance safely to next step without submitting a final signup
        next_css = next(
            (loc["value"] for loc in (next_btn.get("locators") or []) if loc.get("strategy") == "css"),
            None,
        )
        if not next_css:
            warnings.append(f"Step {step_idx} Next button lacks a deterministic CSS selector; stopped multi-step probing.")
            break

        _fill_preview_for_next_step(page, raw_fields)
        try:
            page.locator(next_css).first.click(timeout=2500)
            page.wait_for_timeout(250)
        except Exception as exc:
            warnings.append(f"Unable to advance past step {step_idx} Next button: {exc}")
            break

        # Verify step actually changed or revealed new fields to prevent infinite loops
        after_dom = page.evaluate(_SIGNUP_DOM_INSPECTION_SCRIPT)
        after_form = _pick_signup_form(after_dom.get("forms") or [])
        after_keys = {_field_identity_key(f) for f in (after_form or {}).get("fields", []) if f.get("visible")}
        if after_keys and after_keys.issubset(seen_step_field_keys) and not (after_dom.get("captcha_indicators") or after_dom.get("otp_indicators")):
            warnings.append(f"Step {step_idx} Next click did not reveal new fields; stopped multi-step probing.")
            break

    return SignupFormSchema(
        form_id=form_id,
        page_url=page.url,
        form_action=form_action,
        http_method=http_method,
        fields=all_fields,
        submit_button=submit_button,
        form_step=1,
        total_detected_steps=total_steps,
        has_captcha=bool(all_captcha),
        has_otp=bool(all_otp),
        captcha_indicators=all_captcha,
        otp_indicators=all_otp,
        discovery_warnings=warnings,
    )
