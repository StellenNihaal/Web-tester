"""The conversation logs in by itself and holds forms and screens instead of describing the way (requires web_tester_test)."""
import pytest

import app.api.authentication as auth_api
from app.automation.auth_manager import AuthExecutionResult
from app.database.session import SessionLocal
from app.models.discovery import DiscoveredPage
from app.schemas.chat import ChatDecision
from app.services import chat_screens
from test_chat_flow import CHAT, add_page, add_test, chat, end_job, ready_project, with_ai  # noqa: F401 - chat is a fixture

LOGIN = {
    "name": "Test account", "login_url": "https://staging.shop.example.com/login",
    "credentials": {"username": "qa@example.com", "password": "secret-77", "username_selector": "#u", "password_selector": "#p", "submit_selector": "#s"},
}
WISH = "LISTEN FIRST LOGIN WITH THE CREDENTIALS GIVEN AND THEN RUN THE TEST"


@pytest.fixture
def website(monkeypatch: pytest.MonkeyPatch) -> dict:
    """Stands for the login page of the tested website."""
    state = {"works": True, "tried": 0}

    def log_in(self, profile, project, **_):
        state["tried"] += 1
        return AuthExecutionResult(state["works"], "Logged in" if state["works"] else "Wrong password.", 200, None)

    monkeypatch.setattr(auth_api.AuthManager, "authenticate_frontend", log_in)
    monkeypatch.setattr(auth_api.AuthManager, "session_works", lambda *a, **k: False)
    return state


def project_with_test(chat) -> tuple[str, int, int]:  # noqa: F811
    session = ready_project(chat)
    end_job(session["jobs"][0]["id"], {"pages_discovered": 0})
    test = add_test(session["project_id"], status="approved")
    return f"{CHAT}/{session['id']}", session["project_id"], test


def add_login(chat, project_id: int) -> None:  # noqa: F811
    made = chat.post(f"/api/v1/projects/{project_id}/auth-profiles/frontend", json=LOGIN)
    assert made.status_code == 201, made.text


def send(chat, url: str, text: str) -> dict:  # noqa: F811
    said = chat.post(f"{url}/messages", json={"text": text})
    assert said.status_code == 200, said.text
    return chat.get(url).json()


def test_it_logs_in_and_gets_the_tests_ready_even_when_the_ai_only_talks(chat, website, monkeypatch) -> None:  # noqa: F811
    url, project_id, test = project_with_test(chat)
    add_login(chat, project_id)
    ai = with_ai(monkeypatch, {"action": "answer", "reply": "Could you add the login in the Setup tab?", "suggestions": ["Add login credentials in Setup"]})
    said = send(chat, url, WISH)
    assert website["tried"] == 1
    assert (said["waiting_for"], said["ready_ids"], said["thinking"]) == ("run", [test], False)  # still nothing runs without a yes
    texts = [m["text"] for m in said["messages"]]
    assert "The login works." in texts[-1] and "not explored the pages behind the login" in texts[-1]
    assert said["messages"][-1]["card"]["options"] == [{"label": "Explore Behind the Login", "text": "/explore"}]
    assert not any("Setup tab" in t for t in texts)
    assert '"state": "saved, not tried yet"' in ai.prompts[-1] and "secret-77" not in ai.prompts[-1] and "qa@example.com" not in ai.prompts[-1]


def test_a_missing_login_is_asked_for_in_the_answer_and_the_wish_is_kept(chat, website, monkeypatch) -> None:  # noqa: F811
    url, project_id, test = project_with_test(chat)
    with_ai(monkeypatch, {"action": "log_in", "reply": "I log in.", "then": "run"})
    said = send(chat, url, "log in and run the tests")
    assert said["messages"][-1]["card"]["screens"] == ["add_login", "live_login"] and "then I get the tests ready" in said["messages"][-1]["text"]
    assert chat.post(f"{url}/login").status_code == 409  # nothing was saved

    add_login(chat, project_id)
    website["works"] = False
    chat.post(f"{url}/login")
    said = chat.get(url).json()
    assert "Wrong password" in said["messages"][-1]["text"] and said["messages"][-1]["card"]["screens"] == ["add_login", "live_login"]
    assert said["ready_ids"] == []

    website["works"] = True
    assert chat.post(f"{url}/login").status_code == 200
    said = chat.get(url).json()
    assert said["ready_ids"] == [test] and "secret-77" not in str(said)


def test_after_the_login_it_explores_when_that_was_asked(chat, website) -> None:  # noqa: F811
    url, project_id, _ = project_with_test(chat)
    add_login(chat, project_id)
    said = send(chat, url, "please log in and explore the pages")  # by the rules, without an AI
    assert [j["job_type"] for j in said["jobs"] if j["status"] == "queued"] == ["website_crawl"]

    end_job(said["jobs"][-1]["id"], {"pages_discovered": 0})
    batch = add_page(project_id)
    with SessionLocal() as db:
        db.query(DiscoveredPage).filter(DiscoveredPage.crawl_batch_id == batch).update({"requires_auth": True})
        db.commit()
    said = send(chat, url, "log in and write tests")
    assert [j["job_type"] for j in said["jobs"] if j["status"] == "queued"] == ["frontend_test_generation"]


def test_a_stopped_login_goes_on_with_nothing(chat, website, monkeypatch) -> None:  # noqa: F811
    url, project_id, _ = project_with_test(chat)
    add_login(chat, project_id)
    works = auth_api.AuthManager.authenticate_frontend
    seen = []

    def slow(self, *args, **more):
        now = chat.get(url).json()
        seen.append((now["thinking"], now["activity"]))
        chat.post(f"{url}/stop")
        return works(self, *args, **more)

    monkeypatch.setattr(auth_api.AuthManager, "authenticate_frontend", slow)
    said = send(chat, url, WISH)
    assert seen == [(True, "Logging in")]
    assert said["ready_ids"] == [] and said["messages"][-1]["text"].startswith("I stopped")


def test_screens_come_with_the_answer(chat, monkeypatch) -> None:  # noqa: F811
    url, _, _ = project_with_test(chat)
    with_ai(monkeypatch, {
        "action": "answer", "reply": "You can do that here.", "show": ["schedule", "runs", "rm -rf", 5],
        "suggestions": ["Add login credentials in Setup", "What is risky?"],
    })
    card = send(chat, url, "run the tests every night")["messages"][-1]["card"]
    assert card["screens"] == ["schedule", "add_login"]  # no run exists yet, and what is not on the list is dropped
    assert [o["text"] for o in card["options"]] == ["What is risky?"]  # a place to open is no message to send

    with_ai(monkeypatch, {"action": "answer", "reply": "Settings hold that."})
    assert send(chat, url, "where can I change the screen size?")["messages"][-1]["card"]["screens"] == ["behavior"]


def test_without_an_ai_screens_are_found_by_rules(chat) -> None:  # noqa: F811
    url, _, _ = project_with_test(chat)
    assert send(chat, url, "how do I invite my colleague?")["messages"][-1]["card"]["screens"] == ["share"]
    assert send(chat, url, "add a login")["messages"][-1]["card"]["screens"] == ["add_login"]


def test_it_says_why_no_ai_answers(chat, monkeypatch) -> None:  # noqa: F811
    url, _, _ = project_with_test(chat)
    with_ai(monkeypatch, RuntimeError("Today's free OpenRouter requests are used up"))
    said = send(chat, url, "which tests do we have?")["messages"][-1]
    assert "Today's free OpenRouter requests are used up. Logging in" in said["text"] and said["card"]["screens"] == ["general", "tests"]


@pytest.mark.parametrize("text,login,then", [
    (WISH, True, "run"), ("listen login and make test cases and run", True, "add_tests"), ("Please log in", True, None),
    ("sign in, then run the failed tests again", True, "rerun_failed"), ("login page is broken", False, None),
    ("does the log in work?", False, None), ("test the login", False, None),
])
def test_what_is_a_wish_to_log_in(text: str, login: bool, then: str | None) -> None:
    assert chat_screens.wants_login(text) is login
    if login:
        assert chat_screens.after_login(text) == then


@pytest.mark.parametrize("text,screens", [
    ("Add login credentials in Setup", ["add_login"]), ("Add login tests", []), ("change the login page test", []),
    ("Run the already approved tests", []), ("Show me the failures", []), ("Upload our repo", ["attach_code"]),
    ("Show me all bugs", ["bugs"]), ("Open the SEO check", ["seo"]), ("I want to import our Postman collection", ["api"]),
    ("Where is frontend testing?", ["website"]), ("Show the code analysis", ["code"]), ("Add endpoint tests", ["api"]),
])
def test_what_is_a_wish_to_open_something(text: str, screens: list[str]) -> None:
    assert chat_screens.named_in(text) == screens


def test_an_unknown_screen_or_step_is_no_reason_to_lose_an_answer() -> None:
    decision = ChatDecision.model_validate({"action": "log_in", "reply": "Yes.", "show": "plan", "then": "dance"})
    assert (decision.show, decision.then) == (["plan"], None)
