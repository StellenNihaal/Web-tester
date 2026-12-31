"""Switching the AI model of a project, and OpenAI as a service (requires web_tester_test)."""
import json

import anthropic
import httpx
import httpx2
import pytest

from app.config import settings
from app.database.session import SessionLocal
from app.models.execution import TestRun
from app.models.job import BackgroundJob
from app.models.project import Project
from app.models.reporting import BugReport
from app.services import ai_models, chat_agent, chat_screens
from app.services.anthropic_client import ClaudeClient, ClaudeError
from app.services.openai_client import OpenAIClient, OpenAIError
from app.services.quick_answer import QuickAI
from app.services.report_generator import ReportGeneratorService
from app.services.test_generator import GeminiAPIError, GeminiClient, ai_is_configured
from test_chat_flow import CHAT, chat, draft, end_job, ready_project  # noqa: F401 - chat is a fixture
from test_openrouter_fallback import DAILY_LIMIT, GEMINI_OK, OPENROUTER_OK
from test_project_home import url
from test_project_settings import patch

SOL, LUNA, CARBON, FREE = "openai:gpt-6.2-sol", "openai:gpt-6-luna", "gemini:gemini-4-carbon", "openrouter:z-ai/glm-5.3:free"
OPUS, HAIKU = "anthropic:claude-opus-5-6", "anthropic:claude-haiku-5-5"
KEYS = {"gemini": "gemini-key-1", "openrouter": "openrouter-key-1", "openai": "sk-proj-very-secret-1"}


def said(text: str, finish: str = "stop") -> dict:
    return {"choices": [{"finish_reason": finish, "message": {"content": text}}]}


class Services:
    """Stands in for all three AI services: (status, answer), or a list of them for one request after another."""

    def __init__(self) -> None:
        self.gemini: object = (200, GEMINI_OK)
        self.openrouter: object = (200, OPENROUTER_OK)
        self.openai: object = (200, said('{"from": "openai"}'))
        self.asked: list[tuple[str, str]] = []
        self.bodies: list[dict] = []

    def post(self, address: str, body: dict, headers: dict) -> httpx.Response:
        name = "openai" if "api.openai.com" in address else "openrouter" if "openrouter.ai" in address else "gemini"
        self.asked.append((name, body.get("model") or address.split("models/")[-1].split(":")[0]))
        self.bodies.append(json.loads(json.dumps(body)))
        if name == "openai":
            assert headers == {"Authorization": f"Bearer {KEYS['openai']}"}
        answer = getattr(self, name)
        answer = answer.pop(0) if isinstance(answer, list) else answer
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer[0], json=answer[1], request=httpx.Request("POST", address))

    @property
    def names(self) -> list[str]:
        return [name for name, _ in self.asked]


@pytest.fixture
def services(monkeypatch: pytest.MonkeyPatch) -> Services:
    fake = Services()
    monkeypatch.setattr(httpx.Client, "post", lambda self, address, json, headers: fake.post(address, json, headers))
    monkeypatch.setattr("time.sleep", lambda _: None)
    for name, key in KEYS.items():
        monkeypatch.setattr(settings, f"{name.upper()}_API_KEY", key)
    monkeypatch.setattr(settings, "ANTHROPIC_MODELS", "claude-opus-5-6,claude-haiku-5-5")
    monkeypatch.setattr(settings, "GEMINI_MODEL", "gemini-4-hydrogen")
    monkeypatch.setattr(settings, "GEMINI_MORE_MODELS", "gemini-4-carbon")
    monkeypatch.setattr(settings, "OPENAI_MODELS", "gpt-6.2-sol, gpt-6-luna")
    monkeypatch.setattr(settings, "OPENROUTER_MODEL", "z-ai/glm-5.3:free")
    monkeypatch.setattr(GeminiClient, "_paused_until", 0.0)
    monkeypatch.setattr(GeminiClient, "_pause_reason", None)
    monkeypatch.setattr(QuickAI, "_slow_until", 0.0)
    return fake


def ask(model: str | None = None, client=GeminiClient) -> str:
    with ai_models.using(model):
        return client().generate_json("system", "user")


# --- OpenAI -----------------------------------------------------------------


def test_what_openai_is_sent(services: Services) -> None:
    assert OpenAIClient().generate_json("Write tests.", "The page") == '{"from": "openai"}'
    body = services.bodies[0]
    assert body["model"] == "gpt-6.2-sol" and body["response_format"] == {"type": "json_object"}
    assert "JSON" in body["messages"][0]["content"]  # its JSON mode refuses a request without the word
    assert not {"temperature", "max_tokens"} & set(body)  # refused by models that think


def test_a_model_without_thinking_is_asked_without_it(services: Services) -> None:
    services.openai = [(400, {"error": {"message": "Unsupported parameter", "param": "reasoning_effort"}}), (200, said("{}"))]
    assert OpenAIClient().generate_json("JSON", "x") == "{}"
    assert ["reasoning_effort" in b for b in services.bodies] == [True, False]


def test_a_busy_openai_is_asked_once_more_but_an_empty_account_is_not(services: Services) -> None:
    services.openai = [(429, {"error": {"code": "rate_limit_exceeded"}}), (200, said("{}"))]
    assert OpenAIClient().generate_json("JSON", "x") == "{}" and len(services.asked) == 2
    services.openai = (429, {"error": {"code": "credit_balance_exhausted", "type": "insufficient_quota"}})
    with pytest.raises(OpenAIError, match="no credits left"):
        OpenAIClient().generate_json("JSON", "x")
    assert len(services.asked) == 3


@pytest.mark.parametrize(
    ("answer", "text"),
    [
        ((401, {"error": {"message": f"Incorrect API key provided: {KEYS['openai']}"}}), "does not accept the API key"),
        ((404, {"error": {"code": "model_not_found"}}), "does not offer the model gpt-6.2-sol"),
        ((200, said("{", "length")), "cut off because it was too long"),
        ((200, {"choices": [{"message": {"content": None, "refusal": "No."}}]}), "declined"),
        ((200, {"choices": []}), "empty answer"),
        (httpx.ReadTimeout("slow"), "took too long"),
        (httpx.ConnectError("offline"), "could not be reached"),
    ],
)
def test_openai_errors_are_said_without_the_key(services: Services, answer: object, text: str) -> None:
    services.openai = answer
    with pytest.raises(OpenAIError, match=text) as error:
        OpenAIClient().generate_json("JSON", "x")
    assert KEYS["openai"] not in error.value.detail


# --- Claude ---------------------------------------------------------------------


@pytest.fixture
def claude(services: Services, monkeypatch: pytest.MonkeyPatch) -> dict:
    """The real package talks to a made-up server. `answer` is (status, error), an exception, or (text, stop reason)."""
    state: dict = {"answer": ('{"from": "claude"}', "end_turn"), "bodies": [], "headers": []}

    def reply(request: httpx2.Request) -> httpx2.Response:
        state["bodies"].append(json.loads(request.content))
        state["headers"].append(request.headers)
        answer = state["answer"]
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer[0], int):
            return httpx2.Response(answer[0], json={"type": "error", "error": answer[1]}, headers={"x-should-retry": "false"})
        text, stop = answer
        events = [
            {"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant", "model": "x", "content": [], "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}}},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": "", "signature": ""}},
            {"type": "content_block_stop", "index": 0},
            {"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": text}},
            {"type": "content_block_stop", "index": 1},
            {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 5}},
            {"type": "message_stop"},
        ]
        return httpx2.Response(200, text="".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events), headers={"content-type": "text/event-stream"})

    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "sk-ant-very-secret-1")
    monkeypatch.setattr(ClaudeClient, "_client", lambda self: anthropic.Anthropic(
        api_key=self.api_key, max_retries=0, http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(reply)),
    ))
    return state


@pytest.mark.parametrize("client", [GeminiClient, QuickAI])
def test_claude_works_alone_when_it_is_chosen(services: Services, claude: dict, client) -> None:
    for model in (OPUS, HAIKU):
        assert ask(model, client) == '{"from": "claude"}'
    opus, haiku = claude["bodies"]
    assert opus["model"] == "claude-opus-5-6" and opus["fallbacks"] == "default" and "fallbacks" not in haiku
    assert "JSON" in opus["system"] and opus["output_config"] == {"effort": "medium" if client is GeminiClient else "low"}
    assert not {"temperature", "thinking"} & set(opus) and claude["headers"][0]["authorization"] == "Bearer sk-ant-very-secret-1"
    assert services.asked == []


@pytest.mark.parametrize(
    ("answer", "text"),
    [
        ((401, {"type": "authentication_error", "message": "invalid x-api-key"}), "does not accept the API key"),
        ((404, {"type": "not_found_error", "message": "model"}), "does not offer the model claude-opus-5-6"),
        ((429, {"type": "rate_limit_error", "message": "slow down"}), "request limit is reached"),
        ((400, {"type": "invalid_request_error", "message": "Your credit balance is too low"}), "no credits left"),
        ((529, {"type": "overloaded_error", "message": "Overloaded"}), "Anthropic error 529"),
        (("{", "max_tokens"), "cut off because it was too long"),
        (("", "refusal"), "declined"),
        (("", "end_turn"), "empty answer"),
        (httpx2.ReadTimeout("slow"), "took too long"),
        (httpx2.ConnectError("offline"), "could not be reached"),
    ],
)
def test_claude_errors_are_said_plainly(claude: dict, answer: object, text: str) -> None:
    claude["answer"] = answer
    with pytest.raises(ClaudeError, match=text) as error:
        ClaudeClient().generate_json("JSON", "x")
    assert "sk-ant" not in error.value.detail


def test_json_in_a_code_block_is_unpacked(claude: dict) -> None:
    claude["answer"] = ('```json\n{"a": 1}\n```', "end_turn")
    assert ClaudeClient().generate_json("s", "u") == '{"a": 1}'


# --- Who is asked -------------------------------------------------------------


@pytest.mark.parametrize("client", [GeminiClient, QuickAI])
def test_only_the_chosen_model_is_asked(services: Services, client) -> None:
    for model, asked in (
        (SOL, ("openai", "gpt-6.2-sol")), (LUNA, ("openai", "gpt-6-luna")), (CARBON, ("gemini", "gemini-4-carbon")), (FREE, ("openrouter", "z-ai/glm-5.3:free")),
    ):
        services.asked.clear()
        ask(model, client)
        assert services.asked == [asked]


@pytest.mark.parametrize("client", [GeminiClient, QuickAI])
def test_a_chosen_model_that_fails_hands_the_data_to_nobody_else(services: Services, client) -> None:
    services.openai = (401, {"error": {}})
    with pytest.raises(GeminiAPIError, match="does not accept the API key"):
        ask(SOL, client)
    services.gemini = (429, DAILY_LIMIT)
    with pytest.raises(GeminiAPIError):
        ask(CARBON, client)
    assert set(services.names) == {"openai", "gemini"}
    services.asked.clear()
    for gone in ("openai:gpt-4o", "nonsense"):
        with pytest.raises(GeminiAPIError, match="not available any more"):
            ask(gone, client)
    assert services.asked == []


@pytest.mark.parametrize("client", [GeminiClient, QuickAI])
def test_automatic_asks_openai_last(services: Services, client) -> None:
    assert "gemini" in ask(None, client) and services.names == ["gemini"]
    services.gemini, services.openrouter = (429, DAILY_LIMIT), (402, {"error": {"message": "no credits"}})
    services.asked.clear()
    assert "openai" in ask(None, client)
    assert list(dict.fromkeys(services.names)) == ["gemini", "openrouter", "openai"]


def test_an_openai_key_alone_is_enough(services: Services, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "")
    monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "")
    assert ai_is_configured() and "openai" in ask() and "openai" in ask(None, QuickAI)
    assert set(services.names) == {"openai"} and ai_models.overview().automatic == ["OpenAI"]


# --- The choice of a project -----------------------------------------------------


def test_the_list_says_what_is_missing_and_never_a_key(chat, services, monkeypatch) -> None:  # noqa: F811
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "")
    answer = chat.get("/api/v1/ai/models")
    models = {m["id"]: m for m in answer.json()["models"]}
    assert set(models) == {"gemini:gemini-4-hydrogen", CARBON, SOL, LUNA, FREE, OPUS, HAIKU}
    assert models[OPUS]["label"] == "Claude Opus 5.6" and models[OPUS]["provider"] == "Anthropic"
    assert not models[SOL]["available"] and "OPENAI_API_KEY" in models[SOL]["hint"] and models[SOL]["label"] == "GPT-6.2 Sol"
    assert models[FREE]["available"] and models[FREE]["free"] and "training" in models[FREE]["hint"]
    assert answer.json()["automatic"] == ["Google", "OpenRouter"]
    assert not any(key in answer.text for key in KEYS.values())


def test_switching_is_checked_kept_and_recorded(chat, services, monkeypatch) -> None:  # noqa: F811
    pid = ready_project(chat)["project_id"]
    assert chat.get(f"/api/v1/projects/{pid}").json()["ai_model"] is None
    assert patch(chat, pid, ai_model=SOL).json()["ai_model"] == SOL
    assert patch(chat, pid, name="Shop").json()["ai_model"] == SOL  # not touched
    assert "switched the AI model to GPT-6.2 Sol" in " ".join(a["text"] for a in chat.get(url(pid, "activity")).json())
    assert patch(chat, pid, ai_model="openai:gpt-4o").status_code == 400
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "")
    assert patch(chat, pid, ai_model=LUNA).status_code == 400
    assert patch(chat, pid, ai_model=None).json()["ai_model"] is None


def test_whether_code_may_be_kept_follows_the_model(chat, services) -> None:  # noqa: F811
    pid = ready_project(chat)["project_id"]

    def kept() -> bool:
        return chat.get(f"/api/v1/projects/{pid}/code/options").json()["ai_may_keep_code"]

    assert kept()  # automatic may reach the free model
    for model, expected in ((SOL, False), (FREE, True)):
        patch(chat, pid, ai_model=model)
        assert kept() is expected


def test_the_chat_uses_the_model_and_says_when_it_fails(chat, services, monkeypatch) -> None:  # noqa: F811
    session = ready_project(chat)
    end_job(session["jobs"][0]["id"], {"pages_discovered": 0})
    patch(chat, session["project_id"], ai_model=LUNA)
    monkeypatch.setattr(chat_agent, "ai_is_configured", lambda: True)
    services.asked.clear()
    services.openai = (200, said('{"action": "answer", "reply": "Nothing has run yet."}'))
    where = f"{CHAT}/{session['id']}"
    chat.post(f"{where}/messages", json={"text": "How is it going?"})
    assert chat.get(where).json()["messages"][-1]["text"] == "Nothing has run yet."
    assert services.asked == [("openai", "gpt-6-luna")] and ai_models.chosen() is None

    services.openai = (429, {"error": {"code": "insufficient_quota"}})
    chat.post(f"{where}/messages", json={"text": "How is it going now?"})
    last = chat.get(where).json()["messages"][-1]
    assert "no credits left" in last["text"] and "general" in last["card"]["screens"]  # where another one can be chosen
    assert set(services.names) == {"openai"}


def test_jobs_runs_and_bug_explanations_use_the_model(chat, services, monkeypatch) -> None:  # noqa: F811
    pid = ready_project(chat)["project_id"]
    patch(chat, pid, ai_model=SOL)
    with SessionLocal() as db:
        job = db.query(BackgroundJob).filter(BackgroundJob.project_id == pid).first()
        run = TestRun(project_id=pid, module_type="frontend", status="queued", created_by=db.get(Project, pid).owner_id)
        db.add(run)
        db.commit()
        ids = {BackgroundJob: job.id, TestRun: run.id}
    for owner, owner_id in ids.items():
        seen = ai_models.with_model_of(owner)(lambda _id, extra=None: (_id, extra, ai_models.chosen()))
        assert seen(owner_id, extra=1) == (owner_id, 1, ("openai", "gpt-6.2-sol"))
        assert seen(999_999_999)[2] is None  # deleted meanwhile
    assert ai_models.chosen() is None

    services.asked.clear()
    with SessionLocal() as db:
        monkeypatch.setattr(db, "commit", lambda: None)  # the bug is only made up
        monkeypatch.setattr(db, "refresh", lambda _: None)
        bug = BugReport(
            project_id=pid, module_type="frontend", title="Wrong total", severity="high", route_or_endpoint="/cart", expected_result="12", actual_result="21", details_json={},
        )
        ReportGeneratorService(db=db).generate_ai_explanation(bug)
    assert services.asked and set(services.asked) == {("openai", "gpt-6.2-sol")}
    with SessionLocal() as db:
        db.query(TestRun).filter(TestRun.id == ids[TestRun]).delete()
        db.commit()


def test_every_job_that_asks_an_ai_follows_the_choice() -> None:
    from app.workers import backend_worker, frontend_worker, jobs_worker

    for work in (
        jobs_worker.execute_seo_check_job_sync, jobs_worker.execute_code_analysis_job_sync, jobs_worker.execute_generate_frontend_job_sync,
        jobs_worker.execute_generate_backend_job_sync, frontend_worker.execute_frontend_run_sync, backend_worker.execute_backend_run_sync,
    ):
        assert hasattr(work, "__wrapped__"), work.__name__


def test_a_choice_on_the_start_page_reaches_the_new_project(chat, services) -> None:  # noqa: F811
    assert chat.post(CHAT, json={"text": "Hello", "ai_model": "openai:gpt-4o"}).status_code == 400
    session = chat.begin("Test https://staging.shop.example.com", ai_model=SOL)
    where = f"{CHAT}/{session['id']}"
    assert session["ai_model"] == SOL
    assert chat.patch(where, json={"ai_model": "nonsense"}).status_code == 400
    assert chat.patch(where, json={"ai_model": None}).json()["ai_model"] is None
    assert chat.patch(where, json={"ai_model": LUNA}).json()["ai_model"] == LUNA
    made = chat.post(f"{where}/create-project", json=draft(session)).json()
    assert made["ai_model"] is None and chat.get(f"/api/v1/projects/{made['project_id']}").json()["ai_model"] == LUNA
    assert chat.patch(where, json={"ai_model": SOL}).status_code == 409


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("switch the model", True), ("Please change to another AI model", True), ("use OpenAI", True), ("I want to switch to gpt", True),
        ("add a test for our OpenAI chat widget", False), ("change the car model in the order", False), ("which model of phone is tested?", False),
    ],
)
def test_the_wish_for_another_model_opens_the_setting(text: str, shown: bool) -> None:
    assert ("general" in chat_screens.named_in(text)) is shown
