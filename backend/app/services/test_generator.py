import logging
import math
import re
import threading
import time
from collections.abc import Callable
from typing import Any, Protocol

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.automation.auth_manager import find_project_profile
from app.automation.playwright_script import script_for
from app.config import settings
from app.database.base import utc_now
from app.models.auth_profile import AuthProfile
from app.models.discovery import DiscoveredEndpoint, DiscoveredPage
from app.models.project import Project
from app.models.test_case import TestCase
from app.schemas.test_generation import FrontendGeneratedCase
from app.security.credential_vault import build_ai_safe_auth_summary, decrypt_credentials
from app.security.redaction import redact_sensitive_data
from app.services.crawl_batches import pages_of_batch
from app.services.baseline_tests import (
    existing_account_signup_case,
    is_signup_form,
    login_case,
    page_opens_case,
)
from app.services import ai_models
from app.services.anthropic_client import ClaudeClient
from app.services.openai_client import OpenAIClient
from app.services.openrouter_client import OpenRouterClient, OpenRouterError
from app.services.site_lessons import lessons_for
from app.services.project_context import context_for_tests
from app.services.prompt_templates import (
    BACKEND_SYSTEM_PROMPT,
    FRONTEND_SYSTEM_PROMPT,
    build_backend_prompt,
    build_frontend_prompt,
    build_rag_attribution_metadata,
)
from app.services.destructive_check import destructive_reason
from app.services.test_validator import (
    TestValidationError,
    normalize_route,
    validate_backend_generation,
    validate_frontend_generation,
)
from app.services.website_analyzer import password_form

logger = logging.getLogger(__name__)


_DAILY_LIMIT_TEXT = "The daily Gemini limit"


def _daily_limit_message(upstream: str) -> str | None:
    """Google's long quota text in one plain sentence. None when it is not about the limit per day."""
    if "per day" not in upstream.lower():
        return None
    limit = re.search(r"limit: (\d+)", upstream)
    wait = re.search(r"retry in (?:(\d+)h)?(?:(\d+)m)?", upstream)
    hours = round(int(wait[1] or 0) + int(wait[2] or 0) / 60) if wait else 0
    return (
        f"{_DAILY_LIMIT_TEXT}{f' of {limit[1]} requests' if limit else ''} is used up"
        f"{f' and resets in about {hours} hour(s)' if hours else ''}"
    )


_NO_REQUESTS_LEFT_RE = re.compile(r"limit|quota|credits?|exhausted", re.IGNORECASE)


def no_ai_requests_left(exc: Exception) -> bool:
    """Gemini's daily limit is used up and the backup has nothing left either: asking again only wastes time."""
    code = getattr(exc, "status_code", None)
    return isinstance(exc, GeminiAPIError) and (code in (402, 429) or bool(_NO_REQUESTS_LEFT_RE.search(exc.detail or "")))


def answer_was_too_long(exc: Exception) -> bool:
    """Whether the AI stopped writing because its answer reached the length limit."""
    text = str(exc)
    return "cut off because it was too long" in text or "MAX_TOKENS" in text


def why_ai_round_failed(exc: Exception) -> str:
    """The reason a round of test writing failed, in plain words."""
    if no_ai_requests_left(exc):
        said = " ".join(str(redact_sensitive_data(str(exc))).split())[:240]
        return f"no AI requests are left for now ({said}). The tests written so far are kept"
    if isinstance(exc, TestValidationError):
        return "twice, none of the tests the AI wrote fitted the crawled pages (wrong page, button or field), so they were left out"
    code = getattr(exc, "status_code", None)
    if code == 429:
        return "the AI's usage limit was reached. Try again later"
    if answer_was_too_long(exc):
        return "the AI's answers were too long even for a few tests at a time. Try again later"
    if code == 504:
        return "the AI took too long to answer, twice. Try again, or ask for fewer tests at a time"
    return "the AI service gave an error twice. Try again later"


class GeminiAPIError(RuntimeError):
    """Raised when the upstream Gemini API returns an error or times out."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail

    @property
    def daily_limit_reached(self) -> bool:
        """Whether no request will be answered before the next day, so asking again is pointless."""
        return self.status_code == 429 and self.detail.startswith(_DAILY_LIMIT_TEXT)


class GeminiAnswerError(GeminiAPIError):
    """Gemini works, but this one answer is empty or cut off."""


def ai_is_configured() -> bool:
    """Whether at least one AI service can be asked."""
    return bool(settings.GEMINI_API_KEY.strip() or settings.OPENROUTER_API_KEY.strip() or settings.OPENAI_API_KEY.strip() or settings.ANTHROPIC_API_KEY.strip())


class _WhileAIWrites:
    """While one AI answer is awaited (often a minute or two), the job keeps moving: the percentage creeps from
    `start` towards `end` without reaching it, and the status shows how long it has been waiting."""

    def __init__(self, progress_cb: Callable[[int, str], None] | None, start: int, end: int, say: str, every_s: float = 3.0) -> None:
        self.progress_cb, self.start, self.end, self.say, self.every_s = progress_cb, start, end, say, every_s
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _report(self, elapsed: float) -> None:
        if self.progress_cb is None:
            return
        share = elapsed / (elapsed + 60.0)  # half way after a minute, never all the way
        minutes, seconds = divmod(int(elapsed), 60)
        try:
            self.progress_cb(self.start + int((self.end - self.start) * share), f"{self.say} · {minutes}:{seconds:02d}")
        except Exception:  # the status is a courtesy: it must never stop the work
            logger.debug("Progress update failed", exc_info=True)

    def _tick(self) -> None:
        began = time.monotonic()
        while not self._stop.wait(self.every_s):
            self._report(time.monotonic() - began)

    def __enter__(self) -> "_WhileAIWrites":
        self._report(0.0)
        if self.progress_cb is not None:
            self._thread = threading.Thread(target=self._tick, name="ai-progress", daemon=True)
            self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)


class LLMClientProtocol(Protocol):
    def generate_json(self, system_prompt: str, user_prompt: str) -> str: ...


class GeminiClient:
    """HTTP client for Google Gemini. Text requests go to the model chosen for the project (see ai_models.py); without a
    choice they go to OpenRouter, OpenAI and then Claude when Gemini fails, as far as there are keys."""

    BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"
    _rate_lock = threading.Lock()
    _last_request_ts = 0.0
    MIN_REQUEST_INTERVAL_S = 1.5
    # After a failure the next requests go straight to OpenRouter, instead of waiting for Gemini each time.
    PAUSE_AFTER_FAILURE_S = 300
    PAUSE_AFTER_DAILY_LIMIT_S = 1800
    _paused_until = 0.0
    _pause_reason: "GeminiAPIError | None" = None

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        timeout_s: float = 240.0,  # larger models need two minutes for a full answer
        embedding_model: str | None = None,
        embedding_dimensions: int | None = None,
    ) -> None:
        self.api_key = (api_key if api_key is not None else settings.GEMINI_API_KEY).strip()
        self.model = (model if model is not None else settings.GEMINI_MODEL).strip()
        self.timeout_s = timeout_s
        self.embedding_model = (
            embedding_model if embedding_model is not None else settings.GEMINI_EMBEDDING_MODEL
        ).strip()
        self.embedding_dimensions = (
            embedding_dimensions
            if embedding_dimensions is not None
            else settings.RAG_EMBEDDING_DIMENSIONS
        )

    @classmethod
    def _wait_for_rate_slot(cls) -> None:
        """Space out Gemini API calls slightly to prevent burst 429 errors."""
        with cls._rate_lock:
            now = time.monotonic()
            elapsed = now - cls._last_request_ts
            if elapsed < cls.MIN_REQUEST_INTERVAL_S:
                time.sleep(cls.MIN_REQUEST_INTERVAL_S - elapsed)
            cls._last_request_ts = time.monotonic()

    def generate_json(self, system_prompt: str, user_prompt: str) -> str:
        choice = ai_models.chosen()
        if choice is not None:
            return self._ask_chosen(*choice, system_prompt, user_prompt)
        backups = [b for b in (OpenRouterClient(timeout_s=self.timeout_s), OpenAIClient(timeout_s=self.timeout_s), ClaudeClient(timeout_s=self.timeout_s)) if b.api_key]
        if not backups:
            return self._generate_with_gemini(system_prompt, user_prompt)

        gemini_error = GeminiClient._pause_reason if time.monotonic() < GeminiClient._paused_until else None
        if self.api_key and gemini_error is None:
            try:
                return self._generate_with_gemini(system_prompt, user_prompt)
            except GeminiAPIError as exc:
                gemini_error = exc
                if not isinstance(exc, GeminiAnswerError):
                    pause = self.PAUSE_AFTER_DAILY_LIMIT_S if exc.daily_limit_reached else self.PAUSE_AFTER_FAILURE_S
                    GeminiClient._pause_reason = exc
                    GeminiClient._paused_until = time.monotonic() + pause
                logger.warning("Gemini failed, using a backup (%s): %s", backups[0].model, redact_sensitive_data(str(exc)))
        failed: list[OpenRouterError] = []
        for backup in backups:
            try:
                return backup.generate_json(system_prompt, user_prompt)
            except OpenRouterError as exc:
                failed.append(exc)
                logger.warning("The backup AI %s failed: %s", backup.model, exc.detail)
        said = ". ".join([*(e.detail for e in failed), *([f"Gemini: {gemini_error.detail[:120]}"] if gemini_error else [])])
        raise GeminiAPIError(failed[-1].status_code, said) from failed[-1]

    def _ask_chosen(self, provider: str, model: str, system_prompt: str, user_prompt: str) -> str:
        """Only this model: no other company gets the data when it fails."""
        if not ai_models.usable(f"{provider}:{model}"):
            raise GeminiAPIError(503, f"The AI model of this project ({model}) is not available any more. Choose another one in the settings")
        if provider == "gemini":
            return GeminiClient(model=model, timeout_s=self.timeout_s)._generate_with_gemini(system_prompt, user_prompt)
        client = {"openai": OpenAIClient, "anthropic": ClaudeClient, "openrouter": OpenRouterClient}[provider](model=model, timeout_s=self.timeout_s)
        try:
            return client.generate_json(system_prompt, user_prompt)
        except OpenRouterError as exc:
            raise GeminiAPIError(exc.status_code, exc.detail) from exc

    def _generate_with_gemini(self, system_prompt: str, user_prompt: str) -> str:
        if not self.api_key:
            raise ValueError("GEMINI_API_KEY is not configured.")

        url = f"{self.BASE_URL}/{self.model}:generateContent"
        gen_config: dict[str, object] = {
            "responseMimeType": "application/json",
            "temperature": 0.2,
            "maxOutputTokens": 32768,  # room for a full round of tests
        }
        if any(tag in self.model.lower() for tag in ("gemini-2.5", "gemini-3", "gemini-4")):
            gen_config["thinkingConfig"] = {"thinkingBudget": 1024}

        body = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": gen_config,
        }
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self.api_key,
        }

        last_exc: GeminiAPIError | None = None
        for attempt in range(2):
            self._wait_for_rate_slot()
            try:
                with httpx.Client(timeout=self.timeout_s) as client:
                    response = client.post(url, json=body, headers=headers)
                    response.raise_for_status()
                    data = response.json()
                break
            except httpx.HTTPStatusError as exc:
                status_code = exc.response.status_code
                detail = self._extract_error_detail(exc.response, status_code)
                last_exc = GeminiAPIError(
                    429 if status_code == 429 else 502,
                    detail,
                )
                if status_code in (429, 503) and attempt == 0 and not last_exc.daily_limit_reached:
                    retry_after = exc.response.headers.get("Retry-After")
                    try:
                        delay = min(max(float(retry_after), 1.0), 8.0) if retry_after else 2.5
                    except ValueError:
                        delay = 2.5
                    time.sleep(delay)
                    continue
                raise last_exc from exc
            except httpx.TimeoutException as exc:
                raise GeminiAPIError(504, "Gemini API request timed out. Please try again.") from exc
            except httpx.RequestError as exc:
                raise GeminiAPIError(502, "Failed to connect to Gemini API.") from exc
        else:
            if last_exc is not None:
                raise last_exc

        candidates = data.get("candidates") or []
        if not candidates:
            raise GeminiAnswerError(502, "Gemini API returned no candidates.")
        candidate = candidates[0]
        if candidate.get("finishReason") == "MAX_TOKENS":
            raise GeminiAnswerError(
                502,
                "Gemini response was truncated due to output token limit (MAX_TOKENS). Try reducing Max Test Cases.",
            )
        raw_parts = (candidate.get("content") or {}).get("parts") or []
        text_parts = [str(p["text"]) for p in raw_parts if "text" in p and not p.get("thought")]
        if not text_parts:
            raise GeminiAnswerError(502, "Gemini API returned empty content parts.")
        return "".join(text_parts)

    @staticmethod
    def _extract_error_detail(response: httpx.Response, status_code: int) -> str:
        try:
            payload = response.json()
            msg = ((payload.get("error") or {}).get("message")) or ""
        except Exception:
            msg = ""
        if status_code == 429:
            daily = _daily_limit_message(msg)
            if daily:
                return daily
            return (
                f"Gemini API rate limit reached (HTTP 429). {msg}".strip()
                if msg
                else "Gemini API rate limit reached (HTTP 429). Please wait a moment and try again."
            )
        return f"Gemini API error (HTTP {status_code}): {msg}".strip() if msg else f"Gemini API error (HTTP {status_code})."

    def _post_with_retry(self, url: str, body: dict) -> dict:
        if not self.api_key:
            raise ValueError("GEMINI_API_KEY is not configured.")
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self.api_key,
        }
        last_exc: GeminiAPIError | None = None
        for attempt in range(2):
            self._wait_for_rate_slot()
            try:
                with httpx.Client(timeout=self.timeout_s) as client:
                    response = client.post(url, json=body, headers=headers)
                    response.raise_for_status()
                    return response.json()
            except httpx.HTTPStatusError as exc:
                status_code = exc.response.status_code
                detail = self._extract_error_detail(exc.response, status_code)
                last_exc = GeminiAPIError(429 if status_code == 429 else 502, detail)
                if status_code in (429, 503) and attempt == 0 and not last_exc.daily_limit_reached:
                    retry_after = exc.response.headers.get("Retry-After")
                    try:
                        delay = min(max(float(retry_after), 1.0), 8.0) if retry_after else 2.5
                    except ValueError:
                        delay = 2.5
                    time.sleep(delay)
                    continue
                raise last_exc from exc
            except httpx.TimeoutException as exc:
                raise GeminiAPIError(504, "Gemini API embedding request timed out.") from exc
            except httpx.RequestError as exc:
                raise GeminiAPIError(502, "Failed to connect to Gemini API for embeddings.") from exc
        if last_exc is not None:
            raise last_exc
        raise GeminiAPIError(502, "Gemini API embedding request failed.")

    def _validate_embedding_vector(self, raw_values: object) -> list[float]:
        if not isinstance(raw_values, list) or not raw_values:
            raise GeminiAPIError(502, "Gemini embedding response missing non-empty values vector.")
        if len(raw_values) != self.embedding_dimensions:
            raise GeminiAPIError(
                502,
                f"Gemini embedding dimension mismatch: expected {self.embedding_dimensions}, got {len(raw_values)}.",
            )
        vec: list[float] = []
        for item in raw_values:
            if not isinstance(item, (int, float)) or isinstance(item, bool) or not math.isfinite(float(item)):
                raise GeminiAPIError(502, "Gemini embedding response contains non-finite or invalid number.")
            vec.append(float(item))
        return vec

    def embed_text(self, text: str, *, task_type: str = "RETRIEVAL_DOCUMENT") -> list[float]:
        """Generate a validated embedding vector for a single redacted text string."""
        cleaned = str(redact_sensitive_data(text)).strip()
        if not cleaned:
            raise ValueError("Cannot embed empty text.")
        url = f"{self.BASE_URL}/{self.embedding_model}:embedContent"
        body = {
            "content": {"parts": [{"text": cleaned}]},
            "taskType": task_type,
            "outputDimensionality": self.embedding_dimensions,
        }
        data = self._post_with_retry(url, body)
        values = (data.get("embedding") or {}).get("values")
        return self._validate_embedding_vector(values)

    def embed_batch(
        self,
        texts: list[str],
        *,
        task_type: str = "RETRIEVAL_DOCUMENT",
        batch_size: int | None = None,
    ) -> list[list[float]]:
        """Generate validated embedding vectors in bounded batches with rate limiting and retries."""
        if not texts:
            return []
        cleaned_texts = [str(redact_sensitive_data(t)).strip() for t in texts]
        if any(not t for t in cleaned_texts):
            raise ValueError("Cannot embed batch containing empty text.")

        chunk_sz = max(1, min(100, int(batch_size or settings.RAG_EMBEDDING_BATCH_SIZE)))
        url = f"{self.BASE_URL}/{self.embedding_model}:batchEmbedContents"
        all_vectors: list[list[float]] = []

        for start in range(0, len(cleaned_texts), chunk_sz):
            batch = cleaned_texts[start : start + chunk_sz]
            body = {
                "requests": [
                    {
                        "model": f"models/{self.embedding_model}",
                        "content": {"parts": [{"text": item}]},
                        "taskType": task_type,
                        "outputDimensionality": self.embedding_dimensions,
                    }
                    for item in batch
                ]
            }
            data = self._post_with_retry(url, body)
            embeddings = data.get("embeddings")
            if not isinstance(embeddings, list) or len(embeddings) != len(batch):
                raise GeminiAPIError(
                    502,
                    f"Gemini batchEmbedContents count mismatch: expected {len(batch)}, got {len(embeddings) if isinstance(embeddings, list) else 'invalid'}.",
                )
            for emb in embeddings:
                all_vectors.append(self._validate_embedding_vector((emb or {}).get("values")))
        return all_vectors





# More in one request takes the AI so long that the request can time out, and then nothing is left.
# Fewer, larger requests: the AI's daily limit counts requests, not tests.
_TESTS_PER_REQUEST = 15
_CODE_RE = re.compile(r"^\[[A-Z]+-\d+\]\s*")  # "[FE-004] " before a stored title
_FEWEST_TESTS_PER_REQUEST = 4  # an answer cut off for length is asked again with half as many tests, down to this
_AI_TIME_BUDGET_S = 2700  # for all page groups of one job, so its results are saved before the job's time limit


def _access(page: DiscoveredPage) -> str | None:
    return page.interactive_elements.get("access") if isinstance(page.interactive_elements, dict) else None


def _session_for(case: FrontendGeneratedCase, pages: list[DiscoveredPage]) -> str | None:
    """Whether the test starts signed in, or None for pages crawled before the crawler recorded it."""
    routes = {normalize_route(case.target_route)} | {
        normalize_route(s.url) for s in case.steps if s.action == "navigate" and s.url
    }
    access: dict[str, set[str]] = {}
    for page in pages:
        if _access(page):
            access.setdefault(normalize_route(page.route_path), set()).add(str(_access(page)))
    if not access:
        return case.session
    on_public_page = "public" in access.get(normalize_route(case.target_route), set())
    logs_in = any("{{AUTH_PASSWORD}}" in str(s.value) for s in case.steps)
    if on_public_page and logs_in:
        return "anonymous"
    if case.session is not None:
        return case.session
    return "authenticated" if any(access.get(r) == {"authenticated"} for r in routes) else "anonymous"


def _destructive_reason(case: FrontendGeneratedCase, session: str | None) -> str | None:
    """Why the test changes data on the website, by fixed rules, in case the AI did not mark it."""
    return destructive_reason(
        getattr(case, "title", ""), list(case.steps), session, getattr(case, "target_route", None)
    )


def _looks_destructive(case: FrontendGeneratedCase, session: str | None) -> bool:
    return _destructive_reason(case, session) is not None


def _tests_wanted(page: DiscoveredPage) -> int:
    elements = page.interactive_elements if isinstance(page.interactive_elements, dict) else {}
    fields = [f for form in elements.get("forms") or [] for f in form.get("fields") or form.get("inputs") or []]
    fields += elements.get("standalone_inputs") or []
    if any(f.get("visible") is not False and f.get("type") != "hidden" and not f.get("in_menu") for f in fields):
        return 4
    return 2 if _access(page) == "authenticated" else 1


def _group_pages(pages: list[DiscoveredPage], tests_per_group: int = 12) -> list[list[DiscoveredPage]]:
    """Small groups keep each answer within the AI's output limit. Pages with the most to test come first."""
    groups: list[list[DiscoveredPage]] = []
    size = tests_per_group
    for page in sorted(pages, key=_tests_wanted, reverse=True):
        wanted = _tests_wanted(page)
        if size + wanted > tests_per_group:
            groups.append([])
            size = 0
        groups[-1].append(page)
        size += wanted
    return groups


class TestGeneratorService:
    """Generates, validates, and stores AI test cases in MySQL without executing them."""

    def __init__(
        self,
        db: Session,
        llm_client: LLMClientProtocol | None = None,
        *,
        rag_retriever: object | None = None,
        rag_enabled: bool | None = None,
        job_id: int | None = None,
    ) -> None:
        self.db = db
        self.job_id = job_id  # saved with every test, so the tests of one run stay together
        self.llm_client = llm_client or GeminiClient()
        self.rag_retriever = rag_retriever
        self.rag_enabled = rag_enabled
        self.generation_note: str | None = None  # what the user should know about the last generation
        self.generation_problem: str | None = None  # the exact reason behind the note, without secrets

    def _is_rag_enabled(self) -> bool:
        if self.rag_enabled is not None:
            return bool(self.rag_enabled)
        return bool(settings.RAG_ENABLED)

    def _retrieve_qa_knowledge(
        self,
        *,
        query: str,
        scope: str,
        project_id: int,
        consumer_type: str,
    ):
        if not self._is_rag_enabled():
            return None
        safe_query = str(redact_sensitive_data(query or "")).strip()
        if not safe_query:
            return None
        try:
            from app.schemas.rag import RAGRetrievalFilters
            from app.services.rag_retrieval import RAGRetrievalService

            retriever = self.rag_retriever
            if retriever is None:
                emb_client = self.llm_client if hasattr(self.llm_client, "embed_text") else None
                retriever = RAGRetrievalService(self.db, gemini_client=emb_client)
            return retriever.retrieve(
                safe_query,
                filters=RAGRetrievalFilters(scope=scope),
                project_id=project_id,
                consumer_type=consumer_type,
            )
        except Exception as exc:
            logger.warning(
                "RAG retrieval failed for %s (project_id=%s); continuing without RAG: %s",
                consumer_type,
                project_id,
                redact_sensitive_data(str(exc)),
            )
            return None

    @staticmethod
    def _build_frontend_rag_query(pages: list[DiscoveredPage], focus: str | None) -> str:
        terms: list[str] = ["frontend web testing"]
        if focus:
            terms.append(str(redact_sensitive_data(focus))[:120])
        for p in pages[:10]:
            route = str(p.route_path or "").strip()
            title = str(p.title or "").strip()
            if route:
                terms.append(route[:80])
            if title:
                terms.append(title[:80])
            ie = p.interactive_elements if isinstance(p.interactive_elements, dict) else {}
            if ie.get("forms"):
                terms.append("forms validation")
            if p.requires_auth:
                terms.append("authentication authorization")
        return " ".join(dict.fromkeys(t for t in terms if t))[:600]

    @staticmethod
    def _build_backend_rag_query(endpoints: list[DiscoveredEndpoint], focus: str | None) -> str:
        terms: list[str] = ["backend api testing"]
        if focus:
            terms.append(str(redact_sensitive_data(focus))[:120])
        for ep in endpoints[:12]:
            terms.append(f"{ep.method} {ep.path}"[:80])
            if ep.auth_required:
                terms.append("authentication authorization")
            if ep.is_destructive:
                terms.append("destructive state change")
        return " ".join(dict.fromkeys(t for t in terms if t))[:600]

    def _get_auth_summaries(self, project_id: int, module_type: str) -> list[dict]:
        profiles = (
            self.db.query(AuthProfile)
            .filter(
                AuthProfile.project_id == project_id,
                AuthProfile.module_type == module_type,
                AuthProfile.is_active.is_(True),
            )
            .all()
        )
        return [
            build_ai_safe_auth_summary(
                p.module_type, p.auth_type, p.login_url,
                has_password=p.module_type != "frontend" or bool(decrypt_credentials(p.encrypted_credentials).get("password")),
            )
            for p in profiles
        ]

    def generate_frontend_tests(
        self,
        project: Project,
        *,
        max_cases: int = 10,
        focus: str | None = None,
        cover_all_pages: bool = False,
        crawl_batch_id: int | None = None,
        progress_cb: Callable[[int, str], None] | None = None,
    ) -> list[TestCase]:
        if progress_cb:
            progress_cb(15, "Reading the pages of this crawl")
        # Only this crawl's pages reach the prompt and the validator, so no test can target another crawl's page.
        pages = pages_of_batch(self.db, project.id, crawl_batch_id)
        if not pages:
            raise ValueError("No discovered frontend pages found. Run frontend discovery first.")

        if progress_cb:
            progress_cb(35, f"Preparing what the AI needs to know about {len(pages)} page(s)")
        auth_summaries = self._get_auth_summaries(project.id, "frontend")
        if cover_all_pages:
            return self._generate_for_every_page(project, pages, auth_summaries, focus, progress_cb)
        rag_result = self._frontend_knowledge(project, pages, focus)
        lessons = self._lessons(project)
        earlier = self._earlier_tests(project)  # tests of other batches: new ones should not repeat them
        cases: list[FrontendGeneratedCase] = []
        stored: list[TestCase] = []  # each part is saved when it is written, so its tests show while the rest is written
        size = _TESTS_PER_REQUEST  # smaller when an answer comes back cut off for being too long
        number = asked = 0  # asked: tests asked for in answered parts; a part may bring fewer
        while asked < max_cases:
            number += 1
            failure: Exception | None = None
            for attempt in range(3):  # one bad answer or slow moment should not end the whole batch
                wanted = min(size, max_cases - asked)
                rounds = number - 1 + math.ceil((max_cases - asked) / size)
                part = f" (part {number} of {rounds})" if rounds > 1 else ""
                first = len(cases) + 1
                slice_start = 45 + int(40 * asked / max_cases)
                slice_end = 45 + int(40 * (asked + wanted) / max_cases)
                if attempt == 0:
                    say = f"Writing tests {first}–{len(cases) + wanted} of {max_cases}{part}: waiting for the AI's answer"
                elif failure is not None and answer_was_too_long(failure):
                    say = f"The AI's answer was too long, asking for {wanted} tests at a time{part}"
                else:
                    say = f"The AI's answer could not be used, asking again{part}"
                user_prompt = build_frontend_prompt(
                    project,
                    pages,
                    auth_summaries,
                    max_cases=wanted,
                    focus=focus,
                    rag_chunks=rag_result.chunks if rag_result else None,
                    already_covered=[*earlier, *(f"{c.title} ({c.target_route})" for c in cases)] or None,
                    lessons=lessons,
                )
                try:
                    with _WhileAIWrites(progress_cb, slice_start, slice_end, say):
                        raw_json = self.llm_client.generate_json(FRONTEND_SYSTEM_PROMPT, user_prompt + context_for_tests(self.db, project.id, upload_files=True))
                    new = validate_frontend_generation(raw_json, pages, environment=project.environment_type)[:wanted]
                    for offset, case in enumerate(new, start=len(cases) + 1):  # every part starts counting at FE-001
                        case.test_case_id = f"FE-{offset:03d}"
                    cases += new
                    asked += wanted
                    stored += self._store_frontend_cases(project, pages, new, rag_result)
                    failure = None
                    if progress_cb:
                        progress_cb(slice_end, f"{len(cases)} of {max_cases} tests written")
                    break
                except (GeminiAPIError, TestValidationError) as exc:
                    failure = exc
                    logger.warning(
                        "Round %s of %s, try %s failed: %s", number, rounds, attempt + 1, redact_sensitive_data(str(exc))
                    )
                    if no_ai_requests_left(exc):
                        break
                    if answer_was_too_long(exc) and size > _FEWEST_TESTS_PER_REQUEST:
                        size = max(_FEWEST_TESTS_PER_REQUEST, size // 2)
                    elif attempt == 1:
                        break  # asked twice the same way
            if failure is not None:
                if not cases:
                    raise failure
                self.generation_problem = str(redact_sensitive_data(str(failure)))[:500]
                self.generation_note = f"Only {len(cases)} of {max_cases} tests were written: {why_ai_round_failed(failure)}"
                break
        if progress_cb:
            progress_cb(90, f"{len(stored)} test(s) saved")
        return stored

    def _lessons(self, project: Project) -> list[str]:
        """What earlier runs on this website taught, see site_lessons. Never a reason to stop writing tests."""
        try:
            return lessons_for(self.db, project.id)
        except Exception:  # noqa: BLE001 - the lessons only help
            logger.warning("The lessons from earlier runs could not be read", exc_info=True)
            return []

    def _earlier_tests(self, project: Project, limit: int = 40) -> list[str]:
        try:
            rows = self.db.execute(
                select(TestCase.title, TestCase.target_identifier)
                .where(TestCase.project_id == project.id, TestCase.module_type == "frontend")
                .order_by(TestCase.id.desc())
                .limit(limit)
            ).all()
        except Exception:  # noqa: BLE001
            return []
        return [f"{_CODE_RE.sub('', str(title))} ({target})" for title, target in rows]

    def _frontend_knowledge(self, project: Project, pages: list[DiscoveredPage], focus: str | None) -> Any:
        return self._retrieve_qa_knowledge(
            query=self._build_frontend_rag_query(pages, focus),
            scope="frontend",
            project_id=project.id,
            consumer_type="frontend_gen",
        )

    def _store_frontend_cases(
        self,
        project: Project,
        pages: list[DiscoveredPage],
        cases: list[FrontendGeneratedCase],
        rag_result: Any,
        *,
        created_by_ai: bool = True,
    ) -> list[TestCase]:
        stored: list[TestCase] = []
        for case in cases:
            session = _session_for(case, pages)
            structured_def = {
                "schema_version": "1.0",
                "test_case_id": case.test_case_id,
                "priority": case.priority,
                "preconditions": case.preconditions,
                "start_url": case.target_route,
                "steps": [s.model_dump(exclude_none=True) for s in case.steps],
                "checks": case.checks.model_dump(),
                "rag_metadata": build_rag_attribution_metadata(
                    rag_result, assumptions=case.assumptions
                ),
            }
            script, script_by = script_for(case.title, structured_def["steps"], case.script)
            if script:
                structured_def.update(script=script, script_by=script_by)
            if session is not None:
                structured_def["session"] = session
            reason = _destructive_reason(case, session)
            if reason is None and case.is_destructive:
                reason = "The test writer marked it: it creates, changes or deletes data on the website."
            if reason:
                structured_def["destructive_reason"] = reason
            record = TestCase(
                project_id=project.id,
                crawl_batch_id=pages[0].crawl_batch_id,
                generation_job_id=self.job_id,
                module_type="frontend",
                title=f"[{case.test_case_id}] {case.title}"[:255],
                description=case.description,
                category=case.category,
                severity=case.severity,
                target_identifier=case.target_route,
                is_destructive=bool(reason),
                structured_definition=structured_def,
                expected_result=case.expected_result,
                approval_status="approved",  # by itself: nobody approved it, so approved_by stays empty
                approved_at=utc_now(),
                version=1,
                created_by_ai=created_by_ai,
            )
            self.db.add(record)
            stored.append(record)

        self.db.commit()
        for rec in stored:
            self.db.refresh(rec)
        return stored

    def _generate_for_every_page(
        self,
        project: Project,
        pages: list[DiscoveredPage],
        auth_summaries: list[dict],
        focus: str | None,
        progress_cb: Callable[[int, str], None] | None,
    ) -> list[TestCase]:
        """Ask the AI about a few pages at a time, and fill the gaps with tests that need no AI."""
        pages = [p for p in pages if (p.interactive_elements or {}).get("discovery_status") != "failed"]
        if not pages:
            raise ValueError("None of the discovered pages could be opened. Run frontend discovery again.")
        baseline = self._auth_baseline(project, pages)
        lessons = self._lessons(project)
        covered_titles = [f"{c.title} ({c.target_route})" for c in baseline]
        ai_cases: list[FrontendGeneratedCase] = []
        answers: list[tuple[list[FrontendGeneratedCase], Any]] = []  # the cases of each group and the knowledge used
        errors: list[str] = []
        groups = _group_pages(pages)
        failures_in_a_row = 0
        started = time.monotonic()
        for number, group in enumerate(groups, start=1):
            if time.monotonic() - started > _AI_TIME_BUDGET_S:
                errors.append("The AI took too long")
                break
            if progress_cb:
                progress_cb(35 + int(50 * (number - 1) / len(groups)), f"Writing tests for page group {number} of {len(groups)}")
            # Looked up per group: knowledge about bookings helps the booking pages, not the staff list.
            rag_result = self._frontend_knowledge(project, group, focus)
            prompt = build_frontend_prompt(
                project,
                group,
                auth_summaries,
                max_cases=sum(_tests_wanted(p) for p in group),
                focus=focus,
                rag_chunks=rag_result.chunks if rag_result else None,
                cover_each_page=True,
                already_covered=covered_titles,
                lessons=lessons,
            )
            try:
                raw_json = self.llm_client.generate_json(FRONTEND_SYSTEM_PROMPT, prompt + context_for_tests(self.db, project.id, upload_files=True))
                answers.append((validate_frontend_generation(raw_json, pages, environment=project.environment_type), rag_result))
                ai_cases += answers[-1][0]
                failures_in_a_row = 0
            except (GeminiAPIError, TestValidationError) as exc:
                logger.warning("Test generation for page group %s failed: %s", number, redact_sensitive_data(str(exc)))
                if isinstance(exc, TestValidationError):  # the AI answers, only this answer was no use
                    errors.append("Some answers of the AI could not be used")
                    failures_in_a_row = 0
                    continue
                errors.append(str(redact_sensitive_data(str(exc))))
                failures_in_a_row += 1
                # An overloaded service will not recover within this job.
                if exc.daily_limit_reached or failures_in_a_row >= 2:
                    break

        covered = {normalize_route(c.target_route) for c in baseline + ai_cases}
        for page in pages:
            route = normalize_route(page.route_path)
            # A login or sign-up page is never covered by only opening it.
            if route not in covered and password_form(page) is None:
                covered.add(route)
                baseline.append(page_opens_case(page))
        if not baseline and not ai_cases:
            raise ValueError(errors[0] if errors else "No test could be generated for the discovered pages.")
        if progress_cb:
            progress_cb(90, "Saving generated test cases")
        baseline, kept = self._without_known(project, baseline)
        for number, case in enumerate(baseline + ai_cases, start=1):
            case.test_case_id = f"FE-{number:03d}"
        self.generation_note = (
            f"AI was unavailable for {len(groups) - len(answers)} of {len(groups)} page group(s), so some pages have only basic tests. "
            f"Reason: {errors[-1].rstrip('.')[:220]}"
            if errors
            else None
        )
        stored = kept + self._store_frontend_cases(project, pages, baseline, None, created_by_ai=False)
        for cases, rag_result in answers:
            stored += self._store_frontend_cases(project, pages, cases, rag_result)
        return stored

    def _without_known(
        self, project: Project, cases: list[FrontendGeneratedCase]
    ) -> tuple[list[FrontendGeneratedCase], list[TestCase]]:
        """The built-in tests that are new, and those the project already has: they are the same every time."""
        rows = (
            self.db.query(TestCase)
            .filter(
                TestCase.project_id == project.id, TestCase.module_type == "frontend",
                TestCase.created_by_ai.is_(False), TestCase.approval_status == "approved",
            )
            .order_by(TestCase.id.desc())
            .all()
        )
        known = {(_CODE_RE.sub("", r.title), r.target_identifier, str((r.structured_definition or {}).get("steps"))): r for r in rows}
        new: list[FrontendGeneratedCase] = []
        kept: list[TestCase] = []
        for case in cases:
            row = known.get((case.title, case.target_route, str([s.model_dump(exclude_none=True) for s in case.steps])))
            if row is None:
                new.append(case)
            else:
                kept.append(row)
        return new, kept

    def _auth_baseline(self, project: Project, pages: list[DiscoveredPage]) -> list[FrontendGeneratedCase]:
        profile = find_project_profile(self.db, project.id)
        creds = decrypt_credentials(profile.encrypted_credentials) if profile else {}
        cases: list[FrontendGeneratedCase | None] = []
        done: set[str] = set()
        for page in pages:
            form = password_form(page)
            route = normalize_route(page.route_path)
            if form is None or route in done:
                continue
            done.add(route)
            if not is_signup_form(form, page.route_path):
                cases.append(
                    login_case(page, form, has_account=bool(creds.get("password")), landing_url=creds.get("landing_url"))
                )
            elif "@" in str(creds.get("username") or ""):
                cases.append(existing_account_signup_case(page, form))
        return [c for c in cases if c is not None]

    def _source_code(self, project: Project, endpoints: list[DiscoveredEndpoint]) -> str:
        """The code behind the endpoints, when it was analysed and the user lets the AI read it."""
        from app.services.code_analyzer import code_for_tests

        try:
            return code_for_tests(self.db, project.id, endpoints)
        except Exception:  # noqa: BLE001 - the code only helps
            logger.warning("The analysed code could not be read for the test writer", exc_info=True)
            return ""

    def generate_backend_tests(
        self,
        project: Project,
        *,
        max_cases: int = 10,
        focus: str | None = None,
        progress_cb: Callable[[int, str], None] | None = None,
    ) -> list[TestCase]:
        if progress_cb:
            progress_cb(15, "Reading the API endpoints found")
        endpoints = (
            self.db.query(DiscoveredEndpoint)
            .filter(DiscoveredEndpoint.project_id == project.id)
            .order_by(DiscoveredEndpoint.id.asc())
            .all()
        )
        if not endpoints:
            raise ValueError("No discovered API endpoints found. Run API discovery first.")

        if progress_cb:
            progress_cb(35, f"Preparing what the AI needs to know about {len(endpoints)} endpoint(s)")
        auth_summaries = self._get_auth_summaries(project.id, "backend")
        rag_result = self._retrieve_qa_knowledge(
            query=self._build_backend_rag_query(endpoints, focus),
            scope="backend",
            project_id=project.id,
            consumer_type="backend_gen",
        )
        user_prompt = build_backend_prompt(
            project,
            endpoints,
            auth_summaries,
            max_cases=max_cases,
            focus=focus,
            rag_chunks=rag_result.chunks if rag_result else None,
            source_code=self._source_code(project, endpoints),
        )
        with _WhileAIWrites(progress_cb, 45, 85, f"Writing {max_cases} API test(s): waiting for the AI's answer"):
            raw_json = self.llm_client.generate_json(BACKEND_SYSTEM_PROMPT, user_prompt + context_for_tests(self.db, project.id, upload_files=False))
        if progress_cb:
            progress_cb(85, "Checking and saving the tests")
        validated_cases = validate_backend_generation(raw_json, endpoints)

        stored: list[TestCase] = []
        for case in validated_cases[:max_cases]:
            target_id = f"{case.request.method} {case.request.path}"
            is_destructive = case.is_destructive or case.request.method == "DELETE"
            structured_def = {
                "schema_version": "1.0",
                "test_case_id": case.test_case_id,
                "priority": case.priority,
                "preconditions": case.preconditions,
                "request": case.request.model_dump(exclude_none=True),
                "assertions": case.assertions.model_dump(),
                "rag_metadata": build_rag_attribution_metadata(
                    rag_result, assumptions=case.assumptions
                ),
            }
            record = TestCase(
                project_id=project.id,
                generation_job_id=self.job_id,
                module_type="backend",
                title=f"[{case.test_case_id}] {case.title}"[:255],
                description=case.description,
                category=case.category,
                severity=case.severity,
                target_identifier=target_id[:512],
                is_destructive=is_destructive,
                structured_definition=structured_def,
                expected_result=case.expected_result,
                approval_status="approved",  # by itself: nobody approved it, so approved_by stays empty
                approved_at=utc_now(),
                version=1,
                created_by_ai=True,
            )
            self.db.add(record)
            stored.append(record)

        self.db.commit()
        for rec in stored:
            self.db.refresh(rec)
        return stored
