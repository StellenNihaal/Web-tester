"""Fixed SEO rules: turns what was read from the pages into problems and a score. No AI and no browser here."""
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, NamedTuple
from urllib.parse import urldefrag, urlparse

from app.security.redaction import redact_url
from app.services.website_analyzer import normalize_link

TITLE_MIN, TITLE_MAX = 15, 60
DESCRIPTION_MIN, DESCRIPTION_MAX = 50, 160
LARGE_IMAGE_KB = 500
SLOW_MS, FAIR_MS = 4000, 2500  # Google's limits for "poor" and "needs improvement" (largest contentful paint)
SHIFT_POOR, SHIFT_FAIR = 0.25, 0.1  # the same for layout shift
LONG_CHAIN = 2

SEVERITIES = ("high", "medium", "low")
_PAGE_COST = {"high": 30, "medium": 10, "low": 3}
_SITE_COST = {"high": 30, "medium": 8, "low": 2}


class Rule(NamedTuple):
    area: str
    severity: str
    title: str
    why: str
    fix: str


RULES: dict[str, Rule] = {
    "page_error": Rule(
        "Google access", "high", "Page does not open",
        "The page answers with an error, so Google removes it from its results.",
        "Repair the page, or redirect its address to a page that works.",
    ),
    "hidden_from_google": Rule(
        "Google access", "high", "Page is hidden from Google",
        "The page carries a \"noindex\" mark, which tells Google not to show it.",
        "Remove \"noindex\" from the robots tag or the X-Robots-Tag header, unless the page is hidden on purpose.",
    ),
    "blocked_by_robots": Rule(
        "Google access", "high", "robots.txt blocks this page",
        "Google is not allowed to open the page, so it cannot read what is on it.",
        "Remove the Disallow line that matches this page from robots.txt, unless it is blocked on purpose.",
    ),
    "robots_unavailable": Rule(
        "Google access", "high", "robots.txt answers with a server error",
        "While robots.txt fails, Google may stop visiting the whole website.",
        "Make /robots.txt open normally, or answer \"404 not found\" if you do not need one.",
    ),
    "robots_missing": Rule(
        "Google access", "low", "No robots.txt file",
        "Google still visits the site, but you cannot tell it what to skip or where the sitemap is.",
        "Add a text file at /robots.txt with a line that points to your sitemap.",
    ),
    "sitemap_missing": Rule(
        "Google access", "medium", "No sitemap found",
        "A sitemap lists your pages for Google. Without it, new pages can be found late or not at all.",
        "Create /sitemap.xml and add its address to robots.txt. Most website systems can do this for you.",
    ),
    "sitemap_broken": Rule(
        "Google access", "medium", "Sitemap cannot be read",
        "The address of the sitemap opens, but it does not contain a list of pages in the sitemap format.",
        "Make sure the address gives an XML file, not a normal web page.",
    ),
    "sitemap_bad_address": Rule(
        "Google access", "medium", "Sitemap lists pages that do not open",
        "Google wastes visits on pages that are gone.",
        "Remove these addresses from the sitemap, or repair the pages.",
    ),
    "not_in_sitemap": Rule(
        "Google access", "low", "Page is not in the sitemap",
        "Google can miss the page or find it later than the others.",
        "Add the page to the sitemap.",
    ),
    "title_missing": Rule(
        "Title and description", "high", "Page has no title",
        "The title is the blue line people click in Google. Without it Google makes one up.",
        "Add a <title> that says what the page offers.",
    ),
    "title_long": Rule(
        "Title and description", "low", "Title is too long",
        f"Google usually cuts titles after about {TITLE_MAX} characters.",
        f"Shorten the title to at most {TITLE_MAX} characters, with the important words first.",
    ),
    "title_short": Rule(
        "Title and description", "low", "Title is very short",
        "A very short title says little about the page.",
        f"Use {TITLE_MIN} to {TITLE_MAX} characters: what the page offers, then your brand name.",
    ),
    "title_duplicate": Rule(
        "Title and description", "medium", "Several pages have the same title",
        "People and Google cannot tell these pages apart.",
        "Give every page its own title.",
    ),
    "description_missing": Rule(
        "Title and description", "medium", "Page has no description",
        "The description is the text under the title in Google. Without it Google picks any text from the page.",
        "Add a meta description of one or two sentences about the page.",
    ),
    "description_long": Rule(
        "Title and description", "low", "Description is too long",
        f"Google usually cuts descriptions after about {DESCRIPTION_MAX} characters.",
        f"Shorten the description to at most {DESCRIPTION_MAX} characters.",
    ),
    "description_short": Rule(
        "Title and description", "low", "Description is very short",
        "A very short description gives people little reason to click.",
        f"Use {DESCRIPTION_MIN} to {DESCRIPTION_MAX} characters.",
    ),
    "description_duplicate": Rule(
        "Title and description", "medium", "Several pages have the same description",
        "The pages look the same in Google.",
        "Write a description of its own for every page.",
    ),
    "h1_missing": Rule(
        "Headings", "medium", "Page has no main heading",
        "The main heading (H1) tells Google and visitors what the page is about.",
        "Make the main headline of the page an <h1>.",
    ),
    "h1_several": Rule(
        "Headings", "low", "Page has more than one main heading",
        "Several H1 headings make it less clear what the page is about.",
        "Keep one <h1> and turn the others into <h2>.",
    ),
    "broken_link": Rule(
        "Links", "high", "Page has broken links",
        "Visitors and Google end up on an error page.",
        "Correct or remove the links.",
    ),
    "long_redirect": Rule(
        "Links", "low", "Links take a detour",
        "The link is forwarded several times before the page opens, which costs time.",
        "Let the link point to the final address.",
    ),
    "no_links_to_page": Rule(
        "Links", "low", "No other checked page links here",
        "Google finds pages through links, and sees pages without links as less important.",
        "Link to the page from the menu or from a page about the same topic.",
    ),
    "image_alt_missing": Rule(
        "Images", "medium", "Images have no description",
        "Google and blind visitors cannot know what an image shows without its alt text.",
        "Add a short alt text to each image. For pure decoration use an empty one: alt=\"\".",
    ),
    "image_large": Rule(
        "Images", "medium", "Images are very large",
        f"Images above {LARGE_IMAGE_KB} KB make the page slow, most of all on a phone.",
        "Shrink the images to the size they are shown in and save them as WebP or AVIF.",
    ),
    "canonical_missing": Rule(
        "Duplicate pages", "low", "No canonical tag",
        "The same page can open under several addresses. This tag tells Google which address counts.",
        "Add <link rel=\"canonical\"> with the page's own address.",
    ),
    "canonical_several": Rule(
        "Duplicate pages", "medium", "More than one canonical tag",
        "With several different main addresses Google ignores all of them.",
        "Keep only one canonical tag.",
    ),
    "canonical_other_page": Rule(
        "Duplicate pages", "medium", "Canonical tag points to another page",
        "The page tells Google: show the other page instead of me. That is right only for a copy.",
        "If this is a page of its own, let the tag point to its own address.",
    ),
    "canonical_broken": Rule(
        "Duplicate pages", "high", "Canonical tag points to a page that does not open",
        "The page tells Google to show an address that gives an error.",
        "Correct the address in the canonical tag.",
    ),
    "sharing_missing": Rule(
        "Sharing", "low", "No full preview for WhatsApp, Facebook or LinkedIn",
        "When somebody shares the page, the preview has no chosen title or picture.",
        "Add the og:title and og:image tags.",
    ),
    "sharing_image_broken": Rule(
        "Sharing", "medium", "Sharing picture does not open",
        "The shared link appears without a picture.",
        "Correct the address in the og:image tag.",
    ),
    "structured_data_missing": Rule(
        "Rich results", "low", "No structured data",
        "Structured data (JSON-LD) lets Google show extras such as stars, prices or questions.",
        "Add JSON-LD that fits the page, for example Organization, Product or FAQPage.",
    ),
    "structured_data_broken": Rule(
        "Rich results", "medium", "Structured data has a mistake",
        "Google cannot read it, so no extras are shown.",
        "Correct the JSON. Google's Rich Results Test shows the exact place.",
    ),
    "slow": Rule(
        "Speed and mobile", "medium", "Page is slow",
        f"The main content needs more than {SLOW_MS / 1000:g} seconds. Many visitors leave before that.",
        "Make images smaller, load fewer scripts and check how fast the server answers.",
    ),
    "could_be_faster": Rule(
        "Speed and mobile", "low", "Page could be faster",
        f"The main content needs more than {FAIR_MS / 1000:g} seconds, the time Google calls good.",
        "Make images smaller and load scripts later.",
    ),
    "jumps": Rule(
        "Speed and mobile", "medium", "Page jumps while loading",
        "Content moves while people read or tap. Google counts this against the page.",
        "Give images, ads and embeds a fixed width and height.",
    ),
    "jumps_a_little": Rule(
        "Speed and mobile", "low", "Page moves a little while loading",
        "Content shifts slightly while the page loads.",
        "Give images and embeds a fixed width and height.",
    ),
    "no_viewport": Rule(
        "Speed and mobile", "high", "Page is not made for phones",
        "Phones show the desktop page in tiny letters. Google judges the phone version first.",
        "Add <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\"> and a layout that adapts.",
    ),
    "too_wide": Rule(
        "Speed and mobile", "medium", "Page is wider than a phone screen",
        "Visitors have to scroll sideways.",
        "Find the element that is too wide (often a table or an image) and let it shrink.",
    ),
}
_ORDER = {code: position for position, code in enumerate(RULES)}

TEXT_PROBLEMS = frozenset(code for code in RULES if code.startswith(("title_", "description_")))


@dataclass
class PageFacts:
    """What was read from one page."""

    url: str  # the address that was opened
    final_url: str  # the address after redirects
    status: int | None = 200
    category: str = "other"
    redirects: int = 0
    title: str = ""
    description: str = ""
    h1s: list[str] = field(default_factory=list)
    robots_meta: list[str] = field(default_factory=list)
    robots_header: str = ""
    canonicals: list[str] = field(default_factory=list)
    og_title: str = ""
    og_image: str = ""
    json_ld: int = 0
    json_ld_errors: int = 0
    images_without_alt: list[str] = field(default_factory=list)
    large_images: list[tuple[str, int]] = field(default_factory=list)  # address, KB
    links: list[str] = field(default_factory=list)
    load_ms: int | None = None
    layout_shift: float = 0.0
    viewport: bool = True
    too_wide: bool = False
    text: str = ""  # start of the visible text, only for AI suggestions


@dataclass
class LinkResult:
    status: int | None  # None: could not be checked
    redirects: int = 0


@dataclass
class SiteFacts:
    start_url: str
    is_live: bool  # production; a test site should be hidden from Google
    robots_status: int | None = None  # None: could not be checked
    robots_text: str = ""
    sitemap_state: str = "unknown"  # ok, missing, broken, unknown
    sitemap_url: str = ""
    sitemap_pages: list[str] = field(default_factory=list)
    sitemap_complete: bool = False  # False: only a part of it was read
    link_results: dict[str, LinkResult] = field(default_factory=dict)  # by page_key
    known_links: set[str] = field(default_factory=set)  # links the crawl saw, also on pages behind the login


def page_key(url: str) -> str:
    """One key for the addresses that are the same page to Google: it ignores everything after #."""
    clean = urldefrag(normalize_link(url, url) or url).url
    return clean.rstrip("/")


def is_noindex(page: PageFacts) -> bool:
    directives = [d for meta in page.robots_meta for d in meta.split(",")]
    for part in re.split(r"[,\n]", page.robots_header):
        # "googlebot: noindex" is for Google; "otherbot: noindex" is not.
        bot, colon, rest = part.rpartition(":")
        if not colon or bot.strip().lower() == "googlebot":
            directives.append(rest)
    return any(d.strip().lower() in {"noindex", "none"} for d in directives)


def robots_allows(robots_text: str, url: str, agent: str = "googlebot") -> bool:
    """Google's way of reading robots.txt: the group for its name, then the longest matching rule."""
    groups: dict[str, list[tuple[bool, str]]] = {}
    agents: list[str] = []
    in_rules = False
    for line in robots_text.splitlines():
        name, colon, value = line.split("#", 1)[0].partition(":")
        name, value = name.strip().lower(), value.strip()
        if not colon:
            continue
        if name == "user-agent":
            if in_rules:
                agents, in_rules = [], False
            agents.append(value.lower())
            groups.setdefault(value.lower(), [])  # a group without rules allows everything
        elif name in {"allow", "disallow"}:
            in_rules = True
            if value:
                for a in agents:
                    groups[a].append((name == "allow", value))
    rules = groups[agent] if agent in groups else groups.get("*", [])

    parsed = urlparse(url)
    target = (parsed.path or "/") + (f"?{parsed.query}" if parsed.query else "")
    best = (-1, True)
    for allowed, pattern in rules:
        body = re.sub(r"\*+", "*", pattern.rstrip("$"))
        regex = ".*".join(re.escape(part) for part in body.split("*")) + ("$" if pattern.endswith("$") else "")
        if re.match(regex, target):
            best = max(best, (len(pattern), allowed))
    return best[1]


def _short(text: str, limit: int = 120) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _examples(urls: list[str], limit: int = 3) -> str:
    unique = list(dict.fromkeys(urls))
    shown = ", ".join(_short(redact_url(u)) for u in unique[:limit])
    return shown + (f" and {len(unique) - limit} more" if len(unique) > limit else "")


class _Findings:
    def __init__(self) -> None:
        self.by_code: dict[str, list[dict[str, str]]] = defaultdict(list)
        self.page_codes: dict[str, list[str]] = defaultdict(list)
        self.site_codes: set[str] = set()

    def page(self, page: PageFacts, code: str, detail: str = "") -> None:
        self.by_code[code].append({"url": redact_url(page.final_url), "detail": detail})
        self.page_codes[page.final_url].append(code)

    def site(self, code: str, url: str, detail: str = "") -> None:
        self.by_code[code].append({"url": redact_url(url), "detail": detail})
        self.site_codes.add(code)


def _is_error(result: LinkResult | None) -> bool:
    """Only clear answers count: a refused or timed-out visit can be the site's protection against robots."""
    if result is None or result.status is None:
        return False
    return result.status in (404, 410) or result.status >= 500


def _check_texts(found: _Findings, page: PageFacts) -> None:
    if not page.title:
        found.page(page, "title_missing")
    elif len(page.title) > TITLE_MAX:
        found.page(page, "title_long", f"{len(page.title)} characters: {_short(page.title)}")
    elif len(page.title) < TITLE_MIN:
        found.page(page, "title_short", page.title)

    if not page.description:
        found.page(page, "description_missing")
    elif len(page.description) > DESCRIPTION_MAX:
        found.page(page, "description_long", f"{len(page.description)} characters")
    elif len(page.description) < DESCRIPTION_MIN:
        found.page(page, "description_short", page.description)

    if not page.h1s:
        found.page(page, "h1_missing")
    elif len(page.h1s) > 1:
        found.page(page, "h1_several", _short(" | ".join(page.h1s), 200))

    missing = [name for name, value in (("og:title", page.og_title), ("og:image", page.og_image)) if not value]
    if missing:
        found.page(page, "sharing_missing", f"Missing: {', '.join(missing)}")
    if page.json_ld_errors:
        found.page(page, "structured_data_broken", f"{page.json_ld_errors} block(s) cannot be read")
    elif not page.json_ld:
        found.page(page, "structured_data_missing")


def _check_canonical(found: _Findings, page: PageFacts, site: SiteFacts) -> bool:
    """True if the page hands over to another one, so that its own texts may repeat."""
    targets = list(dict.fromkeys(page_key(c) for c in page.canonicals))
    if not targets:
        found.page(page, "canonical_missing")
        return False
    if len(targets) > 1:
        found.page(page, "canonical_several", _examples(page.canonicals))
        return False
    target = targets[0]
    if _is_error(site.link_results.get(target)):
        found.page(page, "canonical_broken", _examples(page.canonicals))
        return True
    own = page_key(page.final_url)
    if target == own:
        return False
    # The same address without its ?parameters is the usual, correct use.
    if target != own.split("?", 1)[0].rstrip("/"):
        found.page(page, "canonical_other_page", f"Points to {_examples(page.canonicals)}")
    return True


def _check_links(found: _Findings, page: PageFacts, site: SiteFacts, linked: set[str]) -> None:
    broken, detours = [], []
    for link in page.links:
        result = site.link_results.get(page_key(link))
        if result is None:
            continue
        if _is_error(result):
            broken.append(link)
        elif result.redirects >= LONG_CHAIN:
            detours.append(link)
    if broken:
        found.page(page, "broken_link", _examples(broken))
    if detours:
        found.page(page, "long_redirect", _examples(detours))
    keys = {page_key(page.url), page_key(page.final_url)}
    is_start = page_key(site.start_url) in keys or urlparse(page.final_url).path in ("", "/")
    if not is_start and not keys & linked:
        found.page(page, "no_links_to_page")


def _check_speed_and_mobile(found: _Findings, page: PageFacts) -> None:
    if page.load_ms is not None and page.load_ms > FAIR_MS:
        found.page(page, "slow" if page.load_ms > SLOW_MS else "could_be_faster", f"{page.load_ms / 1000:.1f} seconds")
    if page.layout_shift > SHIFT_FAIR:
        found.page(
            page,
            "jumps" if page.layout_shift > SHIFT_POOR else "jumps_a_little",
            f"Layout shift {page.layout_shift:.2f} (good is below {SHIFT_FAIR})",
        )
    if not page.viewport:
        found.page(page, "no_viewport")
    elif page.too_wide:
        found.page(page, "too_wide")
    if page.images_without_alt:
        count = len(page.images_without_alt)
        found.page(page, "image_alt_missing", f"{count} image(s): {_examples(page.images_without_alt)}")
    if page.large_images:
        found.page(
            page, "image_large", ", ".join(f"{_short(redact_url(u))} ({kb} KB)" for u, kb in page.large_images[:3])
        )


def _check_site(found: _Findings, site: SiteFacts, notes: list[str]) -> None:
    root = "{0.scheme}://{0.netloc}".format(urlparse(site.start_url))
    if site.robots_status is None:
        notes.append("robots.txt could not be checked.")
    elif site.robots_status >= 500:
        found.site("robots_unavailable", f"{root}/robots.txt", f"Answer {site.robots_status}")
    elif site.robots_status in (404, 410):
        found.site("robots_missing", f"{root}/robots.txt")
    if site.sitemap_state == "missing":
        found.site("sitemap_missing", site.sitemap_url or f"{root}/sitemap.xml")
    elif site.sitemap_state == "broken":
        found.site("sitemap_broken", site.sitemap_url)
    elif site.sitemap_state == "unknown":
        notes.append("The sitemap could not be checked.")
    for url in site.sitemap_pages:
        result = site.link_results.get(page_key(url))
        if result is not None and _is_error(result):
            found.site("sitemap_bad_address", url, f"Answer {result.status}")


def evaluate(pages: list[PageFacts], site: SiteFacts) -> dict[str, Any]:
    """Problems (grouped by rule), the score of each page and of the site, notes, and the codes per address."""
    found = _Findings()
    notes: list[str] = []
    _check_site(found, site, notes)

    linked = {page_key(link) for link in site.known_links}
    for page in pages:
        linked |= {page_key(link) for link in page.links} - {page_key(page.final_url)}
    in_sitemap = {page_key(u) for u in site.sitemap_pages}
    sitemap_is_known = site.sitemap_state == "ok" and site.sitemap_complete

    repeats: dict[str, dict[str, list[PageFacts]]] = {"title": defaultdict(list), "description": defaultdict(list)}
    hidden_test_pages = 0
    for page in pages:
        if page.status is not None and page.status >= 400:
            found.page(page, "page_error", f"Answer {page.status}")
            continue

        noindex = is_noindex(page)
        blocked = not robots_allows(site.robots_text, page.final_url)
        is_login = page.category == "authentication"  # hiding login and sign-up pages is normal
        if not site.is_live:
            hidden_test_pages += noindex or blocked
        elif not is_login:
            if noindex:
                found.page(page, "hidden_from_google")
            elif blocked:
                found.page(page, "blocked_by_robots")

        # Google shows no texts of a hidden page. On a test site they are checked all the same.
        if not (site.is_live and (noindex or blocked)):
            _check_texts(found, page)
            if not _check_canonical(found, page, site):
                for name, groups in repeats.items():
                    if text := getattr(page, name):
                        groups[text.lower()].append(page)
                listed = {page_key(page.url), page_key(page.final_url)} & in_sitemap
                if sitemap_is_known and not listed and not noindex and not is_login:
                    found.page(page, "not_in_sitemap")
            if page.og_image and _is_error(site.link_results.get(page_key(page.og_image))):
                found.page(page, "sharing_image_broken", _examples([page.og_image]))
        _check_links(found, page, site, linked)
        _check_speed_and_mobile(found, page)

    for name, groups in repeats.items():
        for same in groups.values():
            if len(same) > 1:
                for page in same:
                    found.page(page, f"{name}_duplicate", f"{len(same)} pages: {_short(getattr(page, name))}")

    if not site.is_live:
        notes.append(
            f"{hidden_test_pages} page(s) are hidden from Google. For a test site that is right, so it is not "
            "counted as a problem. Remember to remove this on the live site."
            if hidden_test_pages
            else "This is a test site, but nothing hides it from Google. It could appear in search results next to "
            "your live site."
        )

    problems = [
        {"code": code, **RULES[code]._asdict(), "pages": places} for code, places in found.by_code.items()
    ]
    problems.sort(key=lambda p: (SEVERITIES.index(p["severity"]), _ORDER[p["code"]]))

    rows = []
    for page in pages:
        codes = found.page_codes[page.final_url]
        cost = sum(_PAGE_COST[RULES[c].severity] for c in codes)
        rows.append(
            {
                "url": redact_url(page.final_url),
                "title": page.title[:255],
                "status": page.status,
                "load_ms": page.load_ms,
                "score": 0 if "page_error" in codes else max(0, 100 - cost),
                "problem_count": len(codes),
            }
        )
    average = sum(row["score"] for row in rows) / len(rows) if rows else 0
    site_cost = sum(_SITE_COST[RULES[c].severity] for c in found.site_codes)
    return {
        "score": max(0, round(average - site_cost)),
        "problems": problems,
        "pages": rows,
        "notes": notes,
        "page_codes": dict(found.page_codes),
    }
