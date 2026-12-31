"""Which AI model works for a project.

Without a choice ("Automatic") Gemini answers, and the other configured services are its backups. A chosen model works
alone: when it fails, that is said, and the data goes to no other service. Models come from the server's settings and keys
stay there; the dashboard only learns whether there is one.
"""
import functools
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from app.config import settings
from app.database.session import SessionLocal
from app.models.project import Project
from app.schemas.ai_models import AIModel, AIModels
from app.services.anthropic_client import claude_models
from app.services.openai_client import openai_models

_chosen: ContextVar[str | None] = ContextVar("ai_model", default=None)

_KEYS = {"anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY", "openai": "OPENAI_API_KEY", "openrouter": "OPENROUTER_API_KEY"}
NAMES = {"anthropic": "Anthropic", "gemini": "Google", "openai": "OpenAI", "openrouter": "OpenRouter"}


NOT_AVAILABLE = "This AI model is not available. Its key is missing on the server, or it is not offered."


def _split(value: str) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()]


def _label(model: str) -> str:
    """"gpt-6.2-sol" -> "GPT-6.2 Sol", "claude-opus-5-6" -> "Claude Opus 5.6", "z-ai/glm-5.3:free" -> "GLM 5.3"."""
    model = re.sub(r"^(claude-.*-\d)-(\d)$", r"\1.\2", model)
    words = model.split("/")[-1].split(":")[0].split("-")
    named = [w.upper() if w.lower() in ("gpt", "glm", "vl", "ai") or re.fullmatch(r"\d+b", w) else w.capitalize() for w in words]
    return re.sub(r"^GPT ", "GPT-", " ".join(named))


def available_models() -> list[AIModel]:
    found = []
    for provider, models in (
        ("anthropic", claude_models()),
        ("openai", openai_models()),
        ("gemini", [settings.GEMINI_MODEL.strip(), *_split(settings.GEMINI_MORE_MODELS)]),
        ("openrouter", _split(settings.OPENROUTER_MODEL)),
    ):
        has_key = bool(getattr(settings, _KEYS[provider]).strip())
        for model in dict.fromkeys(m for m in models if m):
            free = model.endswith(":free")
            found.append(AIModel(
                id=f"{provider}:{model}", provider=NAMES[provider], label=_label(model), available=has_key, free=free,
                hint="Its provider may keep the data for training" if has_key and free else "" if has_key else f"Needs {_KEYS[provider]} in the server's .env file",
            ))
    return found


def overview() -> AIModels:
    chain = [NAMES[p] for p in ("gemini", "openrouter", "openai", "anthropic") if getattr(settings, _KEYS[p]).strip()]
    return AIModels(models=available_models(), automatic=chain)


def name_of(model_id: str) -> str:
    return _label(model_id.partition(":")[2])


def usable(model_id: str | None) -> bool:
    return any(m.id == model_id and m.available for m in available_models())


@contextmanager
def using(model_id: str | None) -> Iterator[None]:
    """Every AI request inside goes to this model. None: automatic."""
    before = _chosen.set(model_id)
    try:
        yield
    finally:
        _chosen.reset(before)


def chosen() -> tuple[str, str] | None:
    """(provider, model) that must answer now. None: automatic."""
    model_id = _chosen.get()
    if not model_id:
        return None
    provider, _, model = model_id.partition(":")
    return provider, model


def with_model_of(owner: Any) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """For the work of a job or a run, whose id comes first: its AI requests go to the model of its project."""

    def decorate(work: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(work)
        def run(owner_id: int, *args: Any, **more: Any) -> Any:
            with SessionLocal() as db:
                model_id = db.query(Project.ai_model).join(owner, owner.project_id == Project.id).filter(owner.id == owner_id).scalar()
            with using(model_id):
                return work(owner_id, *args, **more)

        return run

    return decorate
