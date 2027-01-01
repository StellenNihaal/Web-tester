"""The forms and screens that an answer of the conversation can hold, so that nobody has to look for them.

An answer names them from this fixed list and the page shows each one inside the message: a form, a window or a button
that opens the tab beside the conversation. An AI may name them too, but it only chooses; what is not on the list or
cannot be used yet is dropped.
"""
import re
from typing import get_args

from sqlalchemy.orm import Session

from app.models.execution import TestRun
from app.models.project import Project
from app.models.test_case import TestCase
from app.schemas.chat import Screen

LIMIT = 3

# For the AI: what each one is for.
SCREENS: dict[Screen, str] = {
    "add_login": "form to add or replace the username and password of the tested website",
    "live_login": "browser window in which the user logs in alone: Google, one-time code, CAPTCHA",
    "attach_code": "connect a GitHub repository or upload the code as ZIP",
    "attach_document": "attach requirements or specs",
    "schedule": "form to run the tests every hour, day, week or month",
    "share": "give another person access to the project",
    "plan": "read, tick and run tests",
    "run": "newest run with its live browser",
    "exploration": "pages found and what the site does",
    "tests": "all test cases with their latest results",
    "runs": "past runs",
    "insights": "results over time and what to do next",
    "sources": "code, documents and API description",
    "general": "AI model (Gemini, OpenAI, OpenRouter), project name, extra instructions for the AI, delete the project",
    "environment": "addresses of the website, such as staging and live",
    "behavior": "screen size, phone, login once per run or per test, automatic runs",
    "files": "files that upload tests may use",
    "github": "tests on every pull request",
    "website": "crawl the website again, the pages found, saved logins, write tests for chosen pages",
    "api": "import OpenAPI or Postman, the endpoints found, API logins, write API tests",
    "seo": "SEO check of the website with score and report",
    "code": "check of the connected code: problems and missing tests",
    "bugs": "all bug reports with their status",
}
assert set(SCREENS) == set(get_args(Screen))

_ADD = r"\b(?:add|enter|change|update|replace|save|give|provide|set|put|new|edit|fill in)\b"
# "Add a login" is the form, "add login tests" and "change the login page" are not.
_ACCOUNT = r"(?:\s+[\w'-]+){0,4}?\s+(?:credentials?|passwords?|usernames?|(?:test )?accounts?|log-?ins?|login details)\b(?!\s+(?:page|form|tests?|test cases?|flow|button|screen|field))"
_WORDS: list[tuple[Screen, str]] = [
    ("seo", r"\bseo\b"),
    ("bugs", r"\bbugs\b|\bbug (?:reports?|list)\b"),
    ("api", r"\b(?:open ?api|swagger|postman)\b|\bendpoints?\b|\bapi (?:testing|log-?ins?)\b"),
    ("code", r"\bcode (?:analysis|check|problems)\b"),
    ("website", r"\bcrawl|\b(?:website|front-?end) testing\b|\b(?:discovered|crawled) pages\b"),
    ("live_login", r"live browser|\bcaptcha\b|\botp\b|one-time code|log ?in (?:myself|by hand|manually)"),
    ("add_login", _ADD + _ACCOUNT),
    ("schedule", r"\bschedul|\bnightly\b|\bevery (?:hour|day|night|week|month)\b"),
    ("github", r"\bgithub actions?\b|\bpull requests?\b|\bci\b"),
    ("attach_code", r"\b(?:attach|upload|connect|add|link)\b.{0,30}\b(?:code|repo|repository|github|zip)\b"),
    ("attach_document", r"\b(?:attach|upload|add)\b.{0,30}\b(?:documents?|docs|requirements?|specs?)\b"),
    ("share", r"\bshare\b|\binvite\b|\bteam ?mates?\b|\bcolleagues?\b"),
    ("environment", r"\benvironments?\b"),
    ("behavior", r"\brun behaviou?r\b|\b(?:screen|browser|device|window) size\b|\bviewport\b|\bon (?:a |the )?(?:phone|mobile|tablet)\b"),
    ("files", r"\btest files?\b"),
    ("general", r"\binstructions?\b|\brename\b|\bproject name\b|\bsettings\b|\bai model\b|\b(?:switch|change|choose|select|use) (?:(?:the|your|to|another|a|different) )*(?:model|open ?ai|gpt|gemini)\b"),
    ("insights", r"\binsights?\b|\btrends?\b"),
    ("runs", r"\b(?:past|previous|old|all|earlier) (?:test )?runs\b|\brun history\b|\btest runs\b"),
    ("tests", r"\btest cases\b|\ball (?:the |my )?tests\b"),
    ("plan", r"\b(?:the|my|test) plan\b|\bplan tab\b|\bapprov(?:e|al)\b"),
    ("exploration", r"\bexploration\b|\bpage map\b"),
    ("run", r"\b(?:last|latest|newest|the|view) run\b|\brun results?\b"),
    ("sources", r"\bsources\b"),
]
_GO = re.compile(
    r"^\W*(?:(?:please|ok|okay|now|hey|listen|and|so)\W+)*(?:open|show|view|see|go to|take me|bring me|where|how (?:do|can|to|should)|can i|i (?:want|need|would like) to|let me|"
    r"add|enter|change|switch|choose|select|use (?=open ?ai|gpt|gemini)|update|replace|set|edit|attach|upload|connect|link|invite|share|schedule|review|rename|give)\b", re.I,
)
_LOG_IN = re.compile(
    r"^\W*(?:(?:please|ok|okay|now|hey|listen|first|just|then|you|should|must|can|could|to|and|so|try|i want you)\W+)*(?:log|sign)[ -]?in\b(?!\s+(?:page|form|tests?|test cases?|flow|button|screen|fields?|is|does|with \w+ is)\b)", re.I,
)
_NEXT: list[tuple[str, str]] = [
    ("rerun_failed", r"\bre-?run\b|\brun\b.{0,25}\b(?:failed|again)\b"),
    ("add_tests", r"\b(?:make|write|create|generate|plan|add)\b.{0,25}\btests?\b"),
    ("explore", r"\b(?:explore|look around|crawl|scan)\b"),
    ("run", r"\b(?:run|start|execute)\b|\btest (?:it|the|this|everything)\b"),
]


def named_in(text: str) -> list[Screen]:
    """The screens that a wish to go somewhere or to enter something is about."""
    if not _GO.search(text):
        return []
    return [screen for screen, words in _WORDS if re.search(words, text, re.I)][:LIMIT]


def wants_login(text: str) -> bool:
    """The user tells the agent to log in, and does not ask or report something about the login."""
    return bool(_LOG_IN.search(text)) and "?" not in text


def after_login(text: str) -> str | None:
    """What should follow the login: what is named first."""
    found = [(m.start(), -i, step) for i, (step, words) in enumerate(_NEXT) if (m := re.search(words, text, re.I))]
    # "run the failed tests again" is one wish, although "run" is in it too.
    return min(found, key=lambda f: (f[0], -f[1]))[2] if found else None


def usable(db: Session, project: Project | None, wanted: list[Screen]) -> list[Screen]:
    """Without what would only open an empty or locked page."""
    if project is None:
        return []
    locked: set[Screen] = set()
    if db.query(TestCase.id).filter(TestCase.project_id == project.id, TestCase.approval_status != "rejected").first() is None:
        locked |= {"tests", "plan"}
    if db.query(TestRun.id).filter(TestRun.project_id == project.id).first() is None:
        locked |= {"runs", "run", "insights"}
    return [s for s in dict.fromkeys(wanted) if s not in locked][:LIMIT]
