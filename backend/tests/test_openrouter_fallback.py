"""OpenRouter is asked when Gemini does not answer, and only then."""
import httpx
import pytest

from app.config import settings
from app.services.test_generator import GeminiAPIError, GeminiClient, ai_is_configured

GEMINI_OK = {"candidates": [{"content": {"parts": [{"text": '{"from": "gemini"}'}]}}]}
OPENROUTER_OK = {"choices": [{"finish_reason": "stop", "message": {"content": '{"from": "openrouter"}'}}]}
DAILY_LIMIT = {"error": {"message": "Quota exceeded, limit: 20, requests per day. Please retry in 3h1m13.3s."}}


class Services:
    """Stands in for both AI services. `gemini` and `openrouter` are (status, answer) or an exception."""

    def __init__(self) -> None:
        self.gemini: object = (200, GEMINI_OK)
        self.openrouter: object = (200, OPENROUTER_OK)
        self.asked: list[str] = []
        self.bodies: list[dict] = []
        self.headers: list[dict] = []

    def post(self, url: str, json: dict, headers: dict) -> httpx.Response:
        name = "openrouter" if url.startswith("https://openrouter.ai/") else "gemini"
        self.asked.append(name)
        self.bodies.append(json)
        self.headers.append(headers)
        answer = getattr(self, name)
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer[0], json=answer[1], request=httpx.Request("POST", url))


@pytest.fixture
def services(monkeypatch: pytest.MonkeyPatch) -> Services:
    fake = Services()
    monkeypatch.setattr(httpx.Client, "post", lambda self, url, json, headers: fake.post(url, json, headers))
    monkeypatch.setattr("app.services.test_generator.time.sleep", lambda _: None)
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "gemini-key")
    monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "openrouter-key")
    monkeypatch.setattr(settings, "OPENROUTER_MODEL", "google/gemini-4-hydrogen")
    monkeypatch.setattr(GeminiClient, "_paused_until", 0.0)
    monkeypatch.setattr(GeminiClient, "_pause_reason", None)
    return fake


def ask() -> str:
    return GeminiClient().generate_json("system", "user")


def test_openrouter_is_not_asked_while_gemini_answers(services: Services) -> None:
    assert "gemini" in ask() and services.asked == ["gemini"]


@pytest.mark.parametrize(
    "failure",
    [
        (429, DAILY_LIMIT),
        (400, {"error": {"message": "API key not valid. Please pass a valid API key."}}),
        httpx.ReadTimeout("slow"),
        httpx.ConnectError("offline"),
    ],
)
def test_openrouter_answers_when_gemini_fails_and_gemini_gets_a_pause(services: Services, failure: object) -> None:
    services.gemini = failure
    assert "openrouter" in ask() and services.asked == ["gemini", "openrouter"]
    assert "openrouter" in ask() and services.asked[2:] == ["openrouter"]

    GeminiClient._paused_until = 0.0  # the pause is over and Gemini works again
    services.gemini = (200, GEMINI_OK)
    assert '"gemini"' in ask()


def test_one_unusable_gemini_answer_does_not_pause_gemini(services: Services) -> None:
    services.gemini = (200, {"candidates": []})
    assert "openrouter" in ask()
    services.gemini = (200, GEMINI_OK)
    assert '"gemini"' in ask()


def test_one_key_is_enough(services: Services, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "")
    assert ai_is_configured() and "openrouter" in ask() and services.asked == ["openrouter"]

    monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "")
    assert not ai_is_configured()
    with pytest.raises(ValueError, match="GEMINI_API_KEY is not configured"):
        ask()


def test_without_an_openrouter_key_the_gemini_error_is_reported(
    services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "OPENROUTER_API_KEY", "")
    services.gemini = (429, DAILY_LIMIT)
    for _ in range(2):
        with pytest.raises(GeminiAPIError) as failure:
            ask()
        assert failure.value.daily_limit_reached
    assert services.asked == ["gemini", "gemini"]


@pytest.mark.parametrize(
    ("answer", "status", "reason"),
    [
        ((401, {"error": {"code": 401, "message": "x"}}), 502, "does not accept the API key"),
        ((402, {"error": {"code": 402, "message": "x"}}), 502, "no credits left"),
        ((429, {"error": {"code": 429, "message": "x"}}), 429, "request limit is reached"),
        ((200, {"error": {"code": 503, "message": "provider down"}}), 502, "error 503: provider down"),
        ((200, {"choices": [{"finish_reason": "length", "message": {"content": "{"}}]}), 502, "cut off"),
        ((200, {"choices": []}), 502, "empty answer"),
        (httpx.ReadTimeout("slow"), 504, "too long to answer"),
    ],
)
def test_when_both_fail_both_reasons_are_given(
    services: Services, answer: object, status: int, reason: str
) -> None:
    services.gemini, services.openrouter = (429, DAILY_LIMIT), answer
    with pytest.raises(GeminiAPIError) as failure:
        ask()
    assert failure.value.status_code == status
    assert reason in failure.value.detail and "Gemini: The daily Gemini limit of 20 requests" in failure.value.detail
    assert "openrouter-key" not in failure.value.detail


def test_only_the_prompt_and_the_key_are_sent(services: Services, monkeypatch: pytest.MonkeyPatch) -> None:
    services.gemini = (429, DAILY_LIMIT)
    ask()
    assert services.headers[-1] == {"Authorization": "Bearer openrouter-key"}
    assert [m["content"] for m in services.bodies[-1]["messages"]] == ["system", "user"]
    assert services.bodies[-1]["provider"] == {"data_collection": "deny"}
    assert services.bodies[-1]["reasoning"] == {"effort": "low"}

    monkeypatch.setattr(settings, "OPENROUTER_MODEL", "z-ai/glm-5.3:free")
    ask()
    assert services.bodies[-1]["model"] == "z-ai/glm-5.3:free" and "provider" not in services.bodies[-1]
    assert "models" not in services.bodies[-1]
    assert services.bodies[-1]["reasoning"] == {"enabled": False}  # thinking could use up the whole answer


def test_several_free_models_are_tried_in_turn(services: Services, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "OPENROUTER_MODEL", "z-ai/glm-5.3:free, nvidia/nemotron-3.5-super-vl:free")
    services.gemini = (429, DAILY_LIMIT)
    assert "openrouter" in ask()
    body = services.bodies[-1]
    assert body["model"] == "z-ai/glm-5.3:free"
    assert body["models"] == ["z-ai/glm-5.3:free", "nvidia/nemotron-3.5-super-vl:free"]
    assert "provider" not in body


@pytest.mark.parametrize(
    ("message", "reason"),
    [
        ("Provider returned error", "free OpenRouter models are busy right now"),
        ("Rate limit exceeded: free-models-per-day. Add 10 credits", "free OpenRouter requests are used up"),
    ],
)
def test_busy_and_used_up_free_models_are_told_apart(services: Services, message: str, reason: str) -> None:
    services.gemini, services.openrouter = (429, DAILY_LIMIT), (429, {"error": {"code": 429, "message": message}})
    with pytest.raises(GeminiAPIError) as failure:
        ask()
    assert reason in failure.value.detail and failure.value.status_code == 429


def test_a_free_model_that_must_think_is_asked_again(services: Services, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "OPENROUTER_MODEL", "a/one:free,b/two:free")
    services.gemini = (429, DAILY_LIMIT)
    refusal = {"error": {"code": 400, "message": "Reasoning is mandatory for this endpoint and cannot be disabled."}}
    first = [(400, refusal)]
    monkeypatch.setattr(Services, "openrouter", property(lambda self: first.pop() if first else (200, OPENROUTER_OK), lambda self, value: None), raising=False)
    assert "openrouter" in ask()
    assert [b["reasoning"] for b in services.bodies if "reasoning" in b] == [{"enabled": False}, {"effort": "low"}]
