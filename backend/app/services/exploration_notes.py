"""What an exploration found, as notes a tester would write: by fixed rules from the saved pages, nothing invented."""
import re
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy.orm import Session

from app.models.discovery import DiscoveredEndpoint, DiscoveredPage
from app.models.project import Project
from app.schemas.project_home import ExplorationNotes, NoteSection
from app.security.redaction import redact_sensitive_data
from app.services.project_context import brief_of
from app.services.project_overview import latest_results, login_state

MAX_PAGES = 300
_KINDS = {
    "authentication": "Login and sign-up", "signed_in": "After login", "home": "Home page", "product": "Products and features",
    "pricing": "Pricing", "company": "Company", "contact": "Contact", "legal": "Legal", "resources": "Blog, docs and help",
    "solutions": "Solutions", "error": "Pages that do not work", "other": "Other pages",
}
_FIELD_KINDS = {"email": "email", "password": "password", "file": "file", "date": "date", "checkbox": "checkbox", "radio": "choice", "number": "number"}


def plain(text: Any, limit: int = 80) -> str:
    """Words of the tested website, so that they cannot change how the notes look."""
    words = re.sub(r"[*`\s]+", " ", str(redact_sensitive_data(str(text or "")))).strip()
    return words if len(words) <= limit else f"{words[:limit].rstrip()}…"


def path_of(url: Any) -> str:
    """"https://shop.com/cart?x=1" and "/cart/" are the same page."""
    path = urlsplit(str(url or "")).path.rstrip("/") or "/"
    return path if path.startswith("/") else f"/{path}"


def newest_pages(db: Session, project_id: int) -> list[DiscoveredPage]:
    """The pages of the newest exploration, each path once."""
    batch = (
        db.query(DiscoveredPage.crawl_batch_id).filter(DiscoveredPage.project_id == project_id).order_by(DiscoveredPage.id.desc()).limit(1).scalar()
    )
    query = db.query(DiscoveredPage).filter(DiscoveredPage.project_id == project_id)
    if batch is not None:
        query = query.filter(DiscoveredPage.crawl_batch_id == batch)
    found: dict[str, DiscoveredPage] = {}
    for page in query.order_by(DiscoveredPage.id).limit(MAX_PAGES):
        found.setdefault(path_of(page.route_path), page)
    return list(found.values())


def _seen(page: DiscoveredPage) -> dict[str, Any]:
    return page.interactive_elements if isinstance(page.interactive_elements, dict) else {}


def _behind_login(page: DiscoveredPage) -> bool:
    return _seen(page).get("access") == "authenticated" or page.http_status in (401, 403)


def _field(field: dict[str, Any]) -> str:
    name = plain(next((field[k] for k in ("label", "placeholder", "aria_label", "name") if field.get(k)), ""), 40)
    kind = _FIELD_KINDS.get(str(field.get("type") or ""))
    extra = ", ".join(w for w in (kind if kind and kind not in name.lower() else "", "required" if field.get("required") else "") if w)
    return f"{name or 'a field without a name'}{f' ({extra})' if extra else ''}"


def _forms(page: DiscoveredPage) -> list[str]:
    lines = []
    for form in [f for f in _seen(page).get("forms") or [] if isinstance(f, dict)][:4]:
        fields = [f for f in form.get("fields") or [] if isinstance(f, dict) and f.get("type") not in ("hidden", "submit", "button")]
        if not fields:
            continue
        names = list(dict.fromkeys(_field(f) for f in fields))
        more = f" and {len(names) - 8} more" if len(names) > 8 else ""
        send = next((plain(c.get("text"), 40) for c in form.get("submit_controls") or [] if isinstance(c, dict) and c.get("text")), "")
        lines.append(f"`{path_of(page.route_path)}`: {', '.join(names[:8])}{more}{f' → “{send}”' if send else ''}")
    return lines


def _buttons(page: DiscoveredPage) -> list[str]:
    names = [
        plain(b.get("text") or b.get("aria_label"), 32)
        for b in _seen(page).get("buttons") or []
        if isinstance(b, dict) and b.get("visible", True) and not b.get("in_menu")
    ]
    return [n for n in dict.fromkeys(names) if len(n) > 1][:8]


def _count(number: int, word: str) -> str:
    return f"{number} {word}{'' if number == 1 else 's'}"


def _listed(paths: list[str]) -> str:
    return f"`{paths[0]}`" if len(paths) == 1 else f"{len(paths)} pages, such as `{paths[0]}`"


# Code that an error page shows, such as "App\\Http\\AuthController->login()" or "views.py".
_CODE = re.compile(r"[\w\\\\]+(?:->|::)\w+\(\)|[\w/.-]+\.(?:php|py|rb|java|cs|js|ts)\b(?::\d+)?")


def _server_error(page: DiscoveredPage) -> str:
    """Where a broken page is reached from, and what its error message gives away."""
    seen, path = _seen(page), path_of(page.route_path)
    text = f"`{path}` answers with a server error ({page.http_status})"
    if seen.get("parent_page"):
        text += f". The link to it is on `{path_of(seen['parent_page'])}`, so people run into it"
    shown = " ".join(f"{b.get('text') or ''} {b.get('near_text') or ''}" for b in seen.get("buttons") or [] if isinstance(b, dict))
    place = _CODE.search(shown)
    if place:
        text += f". The error page names `{plain(place[0], 120)}` and shows code to every visitor: that should be off outside development"
    return text


def problems_of(pages: list[DiscoveredPage]) -> list[str]:
    """What went wrong while the pages were opened. It may be a bug; no test has proven it."""
    lines: list[str] = []
    scripts: dict[str, list[str]] = {}
    files: dict[tuple[str, str], list[str]] = {}
    opened = {path_of(p.route_path) for p in pages}
    for page in pages:
        path, seen = path_of(page.route_path), _seen(page)
        status = page.http_status or 0
        if status >= 500:
            lines.append(_server_error(page))
        elif status in (404, 410):
            lines.append(f"`{path}` is linked{f' on `{path_of(parent)}`' if (parent := seen.get('parent_page')) else ''}, but does not exist ({status})")
        elif seen.get("discovery_status") == "failed":
            lines.append(f"`{path}` could not be opened")
        network = seen.get("network_errors")
        for error in (network.get("target_errors") if isinstance(network, dict) else None) or []:
            url = path_of(error.get("url")) if isinstance(error, dict) else ""
            if url and error.get("status") and url not in opened:
                where = files.setdefault((url, str(error["status"])), [])
                if path not in where:
                    where.append(path)
        for error in seen.get("console_errors") or []:
            text = plain(error.get("message") or error.get("text") if isinstance(error, dict) else error, 170)
            # Files that did not load are listed by name; a report-only rule changes nothing for people.
            if text and not re.match(r"(?i)failed to load resource", text) and "report-only" not in text:
                scripts.setdefault(text, []).append(path)
    for (url, status), paths in list(files.items())[:5]:
        kind = {"css": "style file", "js": "script", "png": "picture", "jpg": "picture", "svg": "picture", "webp": "picture"}.get(url.rsplit(".", 1)[-1].lower(), "file")
        effect = {"style file": ", so the page may look wrong", "script": ", so something on the page may not react", "picture": ", so people see a gap"}.get(kind, "")
        lines.append(f"The {kind} `{plain(url, 110)}` does not load ({status}) on {_listed(paths)}{effect}")
    for text, paths in list(scripts.items())[:4]:
        lines.append(f"The browser reports on {_listed(paths)}: “{text}”")
    return lines[:12]


def _explained(page: DiscoveredPage) -> str:
    """One page: who can open it, what is on it, and where it leads."""
    seen, path = _seen(page), path_of(page.route_path)
    title = plain(page.title, 60)
    parts = [f"**`{path}`**{f' “{title}”' if title else ''}, {_KINDS.get(page.category or 'other', 'other page').lower()}, {'opens only after logging in' if _behind_login(page) else 'open to everyone'}."]
    parts += [f"Form: {line.split(': ', 1)[1]}." for line in _forms(page)[:3]]
    names = _buttons(page)
    if names:
        parts.append(f"Buttons: {', '.join(names)}.")
    leads = list(dict.fromkeys(path_of(u) for u in page.navigation_links or [] if isinstance(u, str) and path_of(u) != path))
    if leads:
        parts.append(f"Leads to {', '.join(f'`{u}`' for u in leads[:6])}{f' and {len(leads) - 6} more pages' if len(leads) > 6 else ''}.")
    if seen.get("has_captcha") is True:
        parts.append("It asks for a CAPTCHA, which stops tests.")
    return " ".join(parts)


def _from_brief(text: str) -> list[NoteSection]:
    """The brief that the AI wrote: a paragraph, then titles with lists, see site_brief.to_text."""
    sections = []
    for number, block in enumerate(b for b in text.split("\n\n") if b.strip()):
        lines = block.strip().split("\n")
        items = [line[2:] for line in lines if line.startswith("- ")]
        if number == 0 and not items:
            sections.append(NoteSection(title="What this app is", items=lines, by_ai=True))
        elif items:
            sections.append(NoteSection(title=lines[0], items=items, by_ai=True))
    return sections


def exploration_notes(db: Session, project: Project) -> ExplorationNotes | None:
    pages = newest_pages(db, project.id)
    if not pages:
        return None
    working = [p for p in pages if p.category != "error"]
    inside = [p for p in working if _behind_login(p)]
    sections: list[tuple[str, list[str]]] = []

    about = [f"The app runs at `{project.base_url}` ({project.environment_type})."]
    start = next((p for p in pages if path_of(p.route_path) == "/"), pages[0])
    asked = path_of(_seen(start).get("original_url") or start.url)
    moved = asked != path_of(start.route_path)
    called = f", called “{plain(start.title)}”" if start.title else ""
    about.append(f"Opening `{asked}` sends you on to `{path_of(start.route_path)}`{called}." if moved else f"The start page is `{asked}`{called}.")
    described = plain(_seen(start).get("meta_description"), 200)
    if described:
        about.append(f"It describes itself as: “{described}”")
    about.append(f"I opened {_count(len(pages), 'page')}" + (f", {len(inside)} of them only after logging in." if inside else ", all without a login."))
    if not inside and start.category == "authentication":
        about.append("The start page is the login, so the app itself lies behind it. Log in once in the live browser, and I can explore and test what is inside.")
    endpoints = db.query(DiscoveredEndpoint.id).filter(DiscoveredEndpoint.project_id == project.id).count()
    if endpoints:
        about.append(f"I know {_count(endpoints, 'API endpoint')}.")
    sections.append(("App overview", about))

    login = login_state(db, project.id)
    entry = [p for p in working if p.category == "authentication"]
    signing = [line for p in entry for line in _forms(p)]
    signing = [*signing, *(f"`{path_of(p.route_path)}`" for p in entry if not _forms(p))][:6]
    if login is not None:
        signing.append({"ok": "The saved login works.", "failed": f"The saved login does not work: {plain(login.message, 200) or 'the website refused it'}"}.get(login.state, "A login is saved, but was not tried yet."))
    elif entry or any(p.requires_auth for p in pages):
        signing.append("No login is saved, so I saw only what everyone can see.")
    if signing:
        sections.append(("Sign-in", signing))

    kinds: dict[str, list[str]] = {}
    for page in working:
        title = plain(page.title, 60)
        kinds.setdefault(page.category or "other", []).append(f"`{path_of(page.route_path)}`{f' {title}' if title else ''}")
    lines = []
    for kind, items in kinds.items():
        lines.append(f"{_KINDS.get(kind, plain(kind.replace('_', ' ').capitalize()))} ({len(items)}): {', '.join(items[:8])}{f' and {len(items) - 8} more' if len(items) > 8 else ''}")
    if lines:
        sections.append(("Pages", lines))

    sections.append(("Page by page", [*(_explained(p) for p in working[:20]), *([f"and {_count(len(working) - 20, 'more page')}"] if len(working) > 20 else [])]))
    wrong = problems_of(pages)
    if wrong:
        sections.append(("Possible problems", wrong))

    results = latest_results(db, project.id)
    if results:
        passed = sum(r.status == "passed" for r in results)
        learned = [f"{passed} of {len(results)} tests that ran pass."]
        causes: dict[str, int] = {}
        for r in results:
            if r.cause:
                causes[r.cause] = causes.get(r.cause, 0) + 1
        learned += [f"{cause}: {_count(count, 'test')}" for cause, count in sorted(causes.items(), key=lambda c: -c[1])[:5]]
        sections.append(("Learned from past runs", learned))
    brief = brief_of(db, project.id)
    return ExplorationNotes(
        explored_at=max(p.discovered_at for p in pages), pages=len(pages), behind_login=len(inside),
        has_explanation=brief is not None,
        sections=[*(_from_brief(brief.text) if brief else []), *(NoteSection(title=t, items=i) for t, i in sections if i)],
    )
