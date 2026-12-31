"""OpenAI (https://platform.openai.com) as an AI service: chosen for a project, or the last backup of Automatic."""
import time
from typing import Any

import httpx

from app.config import settings
from app.security.redaction import redact_sensitive_data
from app.services.openrouter_client import OpenRouterError

_NO_CREDIT = ("credit_balance_exhausted", "insufficient_quota", "spend_limit_exceeded")


class OpenAIError(OpenRouterError):
    """OpenAI refused the request, did not answer, or gave an answer that cannot be used."""


def openai_models() -> list[str]:
    return [m.strip() for m in settings.OPENAI_MODELS.split(",") if m.strip()]


def _error(status: int, error: dict[str, Any], model: str) -> OpenAIError:
    kind = f"{error.get('code') or ''} {error.get('type') or ''}"
    if status == 401:
        return OpenAIError(502, "OpenAI does not accept the API key")
    if any(k in kind for k in _NO_CREDIT):
        return OpenAIError(429, "The OpenAI account has no credits left, or its spending limit is reached")
    if status == 429:
        return OpenAIError(429, "The OpenAI request limit is reached. Try again in a minute")
    if status == 404:
        return OpenAIError(502, f"OpenAI does not offer the model {model} to this account")
    text = str(redact_sensitive_data(str(error.get("message") or "")))[:200]
    return OpenAIError(502, f"OpenAI error {status}{f': {text}' if text else ''}")


class OpenAIClient:
    URL = "https://api.openai.com/v1/chat/completions"

    def __init__(self, api_key: str | None = None, model: str | None = None, timeout_s: float = 240.0) -> None:
        self.api_key = (api_key if api_key is not None else settings.OPENAI_API_KEY).strip()
        self.model = model or next(iter(openai_models()), "")
        self.timeout_s = timeout_s

    def generate_json(self, system_prompt: str, user_prompt: str) -> str:
        if not self.api_key:
            raise ValueError("OPENAI_API_KEY is not configured.")
        if "json" not in f"{system_prompt}{user_prompt}".lower():  # OpenAI refuses its JSON mode otherwise
            system_prompt += "\nReturn ONLY JSON."
        # No temperature: these models think first and may accept only their own.
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}],
            "response_format": {"type": "json_object"},
            "max_completion_tokens": 32768,  # thinking counts too
            "reasoning_effort": "low",
        }
        try:
            with httpx.Client(timeout=self.timeout_s) as client:
                status, data, wait = self._post(client, body)
                error = data.get("error") if isinstance(data.get("error"), dict) else {}
                if status == 400 and "reasoning_effort" in f"{error.get('param')} {error.get('message')}":
                    body.pop("reasoning_effort")  # a model without thinking
                    status, data, wait = self._post(client, body)
                elif status == 503 or (status == 429 and not any(k in f"{error.get('code')} {error.get('type')}" for k in _NO_CREDIT)):
                    time.sleep(wait)
                    status, data, wait = self._post(client, body)
        except httpx.TimeoutException as exc:
            raise OpenAIError(504, "OpenAI took too long to answer") from exc
        except httpx.RequestError as exc:
            raise OpenAIError(502, "OpenAI could not be reached") from exc
        if status >= 400 or data.get("error"):
            raise _error(status, data["error"] if isinstance(data.get("error"), dict) else {}, self.model)
        choice = (data.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        if choice.get("finish_reason") == "length":
            raise OpenAIError(502, "The answer from OpenAI was cut off because it was too long")
        if message.get("refusal"):
            raise OpenAIError(502, "OpenAI declined to answer this request")
        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            raise OpenAIError(502, "OpenAI returned an empty answer")
        return content

    def _post(self, client: httpx.Client, body: dict[str, Any]) -> tuple[int, dict[str, Any], float]:
        response = client.post(self.URL, json=body, headers={"Authorization": f"Bearer {self.api_key}"})
        try:
            data = response.json()
        except ValueError:
            data = {"error": {"message": "unreadable answer"}}
        try:
            wait = min(max(float(response.headers.get("Retry-After", 2.5)), 1.0), 8.0)
        except ValueError:
            wait = 2.5
        return response.status_code, data if isinstance(data, dict) else {}, wait
