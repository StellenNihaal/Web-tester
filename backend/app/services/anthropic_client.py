"""Claude, by Anthropic (https://platform.claude.com), as an AI service: chosen for a project, or the last backup of Automatic."""
import re

import anthropic

from app.config import settings
from app.security.redaction import redact_sensitive_data
from app.services.openrouter_client import OpenRouterError


class ClaudeError(OpenRouterError):
    """Claude refused the request, did not answer, or gave an answer that cannot be used."""


def claude_models() -> list[str]:
    return [m.strip() for m in settings.ANTHROPIC_MODELS.split(",") if m.strip()]


class ClaudeClient:
    def __init__(self, api_key: str | None = None, model: str | None = None, timeout_s: float = 240.0) -> None:
        self.api_key = (api_key if api_key is not None else settings.ANTHROPIC_API_KEY).strip()
        self.model = model or next(iter(claude_models()), "")
        self.timeout_s = timeout_s

    def _client(self) -> anthropic.Anthropic:
        return anthropic.Anthropic(api_key=self.api_key, timeout=self.timeout_s, max_retries=1)

    def generate_json(self, system_prompt: str, user_prompt: str) -> str:
        if not self.api_key:
            raise ValueError("ANTHROPIC_API_KEY is not configured.")
        # When a safety filter stops a harmless test, another Claude model answers. Haiku has no such stand-in.
        stand_in = {} if "haiku" in self.model else {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
        try:
            # Streamed, because a long answer would otherwise run into the time limit of one request.
            with self._client().beta.messages.stream(
                model=self.model,
                max_tokens=32000,  # thinking counts too
                system=f"{system_prompt}\nReturn ONLY the JSON, without any text around it.",
                messages=[{"role": "user", "content": user_prompt}],
                output_config={"effort": "low" if self.timeout_s <= 60 else "medium"},  # quick while somebody waits in the chat
                **stand_in,
            ) as stream:
                message = stream.get_final_message()
        except anthropic.APITimeoutError as exc:
            raise ClaudeError(504, "Claude took too long to answer") from exc
        except anthropic.APIConnectionError as exc:
            raise ClaudeError(502, "Claude could not be reached") from exc
        except anthropic.AuthenticationError as exc:
            raise ClaudeError(502, "Anthropic does not accept the API key") from exc
        except anthropic.NotFoundError as exc:
            raise ClaudeError(502, f"Anthropic does not offer the model {self.model} to this account") from exc
        except anthropic.RateLimitError as exc:
            raise ClaudeError(429, "The Anthropic request limit is reached. Try again in a minute") from exc
        except anthropic.APIStatusError as exc:
            text = str(redact_sensitive_data(exc.message))
            if exc.status_code == 402 or "credit balance" in text.lower():
                raise ClaudeError(429, "The Anthropic account has no credits left") from exc
            raise ClaudeError(502, f"Anthropic error {exc.status_code}: {text[:200]}") from exc
        if message.stop_reason == "refusal":
            raise ClaudeError(502, "Claude declined to answer this request")
        if message.stop_reason == "max_tokens":
            raise ClaudeError(502, "The answer from Claude was cut off because it was too long")
        text = "".join(block.text for block in message.content if block.type == "text").strip()
        fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, re.S)
        if not text:
            raise ClaudeError(502, "Claude returned an empty answer")
        return fenced.group(1) if fenced else text
