"""OpenRouter (https://openrouter.ai) as the second AI service, used when Gemini does not answer."""
from typing import Any

import httpx

from app.config import settings
from app.security.redaction import redact_sensitive_data


class OpenRouterError(RuntimeError):
    """OpenRouter refused the request, did not answer, or gave an answer that cannot be used."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


_REASONS = {
    401: "OpenRouter does not accept the API key",
    402: "The OpenRouter account has no credits left",
    429: "The OpenRouter request limit is reached",
}


def _error(code: object, message: object) -> OpenRouterError:
    status = code if isinstance(code, int) else 502
    text = str(redact_sensitive_data(str(message or "")))[:200]
    detail = _REASONS.get(status) or f"OpenRouter error {status}{f': {text}' if text else ''}"
    if status == 429 and "free-models-per-day" in text:
        detail = "Today's free OpenRouter requests are used up"
    elif status == 429 and "provider returned error" in text.lower():
        detail = "The free OpenRouter models are busy right now. Try again in a few minutes"
    return OpenRouterError(429 if status == 429 else 502, detail)


class OpenRouterClient:
    URL = "https://openrouter.ai/api/v1/chat/completions"

    def __init__(self, api_key: str | None = None, model: str | None = None, timeout_s: float = 240.0) -> None:
        self.api_key = (api_key if api_key is not None else settings.OPENROUTER_API_KEY).strip()
        # One model, or several separated by commas: OpenRouter tries the next when one is busy or down.
        self.models = [m.strip() for m in (model if model is not None else settings.OPENROUTER_MODEL).split(",") if m.strip()]
        self.model = ", ".join(self.models)
        self.timeout_s = timeout_s

    def generate_json(self, system_prompt: str, user_prompt: str) -> str:
        body: dict[str, Any] = {
            "model": self.models[0] if self.models else "",
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0.2,
            "max_tokens": 16384,
            "reasoning": {"effort": "low"},
        }
        if len(self.models) > 1:
            body["models"] = self.models
        if any(m.endswith(":free") for m in self.models):
            # Free models can spend the whole answer length on thinking and write nothing (seen with Nemotron).
            body["reasoning"] = {"enabled": False}
        else:
            # The prompt describes pages behind a login: only providers that do not keep it for training.
            # Free models are mostly offered by providers that do, so there it would leave none.
            body["provider"] = {"data_collection": "deny"}
        try:
            return self._ask(body)
        except OpenRouterError as exc:
            # When the first model is busy the next one answers, and some of them cannot work without thinking.
            if "reasoning is mandatory" not in exc.detail.lower():
                raise
            return self._ask({**body, "reasoning": {"effort": "low"}})

    def _ask(self, body: dict[str, Any]) -> str:
        try:
            with httpx.Client(timeout=self.timeout_s) as client:
                response = client.post(self.URL, json=body, headers={"Authorization": f"Bearer {self.api_key}"})
            data = response.json()
        except httpx.TimeoutException as exc:
            raise OpenRouterError(504, "OpenRouter took too long to answer") from exc
        except httpx.RequestError as exc:
            raise OpenRouterError(502, "OpenRouter could not be reached") from exc
        except ValueError as exc:
            raise _error(response.status_code, "unreadable answer") from exc

        data = data if isinstance(data, dict) else {}
        choice = (data.get("choices") or [{}])[0]
        # A provider's error can also arrive in an answer with status 200.
        error = data.get("error") or choice.get("error")
        if error or response.status_code >= 400:
            error = error if isinstance(error, dict) else {}
            raise _error(error.get("code") or response.status_code, error.get("message"))
        if choice.get("finish_reason") == "length":
            raise OpenRouterError(502, "The answer from OpenRouter was cut off because it was too long")
        content = (choice.get("message") or {}).get("content")
        if not isinstance(content, str) or not content.strip():
            raise OpenRouterError(502, "OpenRouter returned an empty answer")
        return content
