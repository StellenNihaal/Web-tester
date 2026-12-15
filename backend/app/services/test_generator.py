import logging
import math
import threading
import time
from collections.abc import Callable
from typing import Protocol

import httpx
from sqlalchemy.orm import Session

from app.config import settings
from app.models.auth_profile import AuthProfile
from app.models.discovery import DiscoveredEndpoint, DiscoveredPage
from app.models.project import Project
from app.models.test_case import TestCase
from app.security.credential_vault import build_ai_safe_auth_summary
from app.security.redaction import redact_sensitive_data
from app.services.prompt_templates import (
    BACKEND_SYSTEM_PROMPT,
    FRONTEND_SYSTEM_PROMPT,
    build_backend_prompt,
    build_frontend_prompt,
    build_rag_attribution_metadata,
)
from app.services.test_validator import (
    validate_backend_generation,
    validate_frontend_generation,
)

logger = logging.getLogger(__name__)


class GeminiAPIError(RuntimeError):
    """Raised when the upstream Gemini API returns an error or times out."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class LLMClientProtocol(Protocol):
    def generate_json(self, system_prompt: str, user_prompt: str) -> str: ...


class GeminiClient:
    """HTTP client for Google Gemini generateContent structured JSON API."""

    BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"
    _rate_lock = threading.Lock()
    _last_request_ts = 0.0
    MIN_REQUEST_INTERVAL_S = 1.5

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        timeout_s: float = 120.0,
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
        if not self.api_key:
            raise ValueError("GEMINI_API_KEY is not configured.")

        url = f"{self.BASE_URL}/{self.model}:generateContent"
        gen_config: dict[str, object] = {
            "responseMimeType": "application/json",
            "temperature": 0.2,
            "maxOutputTokens": 8192,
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
                if status_code in (429, 503) and attempt == 0:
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
            raise GeminiAPIError(502, "Gemini API returned no candidates.")
        candidate = candidates[0]
        if candidate.get("finishReason") == "MAX_TOKENS":
            raise GeminiAPIError(
                502,
                "Gemini response was truncated due to output token limit (MAX_TOKENS). Try reducing Max Test Cases.",
            )
        raw_parts = (candidate.get("content") or {}).get("parts") or []
        text_parts = [str(p["text"]) for p in raw_parts if "text" in p and not p.get("thought")]
        if not text_parts:
            raise GeminiAPIError(502, "Gemini API returned empty content parts.")
        return "".join(text_parts)

    @staticmethod
    def _extract_error_detail(response: httpx.Response, status_code: int) -> str:
        try:
            payload = response.json()
            msg = ((payload.get("error") or {}).get("message")) or ""
        except Exception:
            msg = ""
        if status_code == 429:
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
                if status_code in (429, 503) and attempt == 0:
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


class TestGeneratorService:
    """Generates, validates, and stores AI test cases in MySQL without executing them."""

    def __init__(
        self,
        db: Session,
        llm_client: LLMClientProtocol | None = None,
        *,
        rag_retriever: object | None = None,
        rag_enabled: bool | None = None,
    ) -> None:
        self.db = db
        self.llm_client = llm_client or GeminiClient()
        self.rag_retriever = rag_retriever
        self.rag_enabled = rag_enabled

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
            build_ai_safe_auth_summary(p.module_type, p.auth_type, p.login_url)
            for p in profiles
        ]

    def generate_frontend_tests(
        self,
        project: Project,
        *,
        max_cases: int = 10,
        focus: str | None = None,
        progress_cb: Callable[[int, str], None] | None = None,
    ) -> list[TestCase]:
        if progress_cb:
            progress_cb(15, "Loading discovered frontend pages")
        pages = (
            self.db.query(DiscoveredPage)
            .filter(DiscoveredPage.project_id == project.id)
            .order_by(DiscoveredPage.id.asc())
            .all()
        )
        if not pages:
            raise ValueError("No discovered frontend pages found. Run frontend discovery first.")

        if progress_cb:
            progress_cb(35, f"Building AI prompt from {len(pages)} discovered page(s)")
        auth_summaries = self._get_auth_summaries(project.id, "frontend")
        rag_result = self._retrieve_qa_knowledge(
            query=self._build_frontend_rag_query(pages, focus),
            scope="frontend",
            project_id=project.id,
            consumer_type="frontend_gen",
        )
        user_prompt = build_frontend_prompt(
            project,
            pages,
            auth_summaries,
            max_cases=max_cases,
            focus=focus,
            rag_chunks=rag_result.chunks if rag_result else None,
        )
        if progress_cb:
            progress_cb(55, "Generating structured frontend test cases via Gemini AI")
        raw_json = self.llm_client.generate_json(FRONTEND_SYSTEM_PROMPT, user_prompt)
        if progress_cb:
            progress_cb(85, "Validating and saving generated test cases")
        validated_cases = validate_frontend_generation(raw_json, pages)

        stored: list[TestCase] = []
        for case in validated_cases[:max_cases]:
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
            record = TestCase(
                project_id=project.id,
                module_type="frontend",
                title=f"[{case.test_case_id}] {case.title}"[:255],
                description=case.description,
                category=case.category,
                severity=case.severity,
                target_identifier=case.target_route,
                is_destructive=False,
                structured_definition=structured_def,
                expected_result=case.expected_result,
                approval_status="pending",
                version=1,
                created_by_ai=True,
            )
            self.db.add(record)
            stored.append(record)

        self.db.commit()
        for rec in stored:
            self.db.refresh(rec)
        return stored

    def generate_backend_tests(
        self,
        project: Project,
        *,
        max_cases: int = 10,
        focus: str | None = None,
        progress_cb: Callable[[int, str], None] | None = None,
    ) -> list[TestCase]:
        if progress_cb:
            progress_cb(15, "Loading discovered API endpoints")
        endpoints = (
            self.db.query(DiscoveredEndpoint)
            .filter(DiscoveredEndpoint.project_id == project.id)
            .order_by(DiscoveredEndpoint.id.asc())
            .all()
        )
        if not endpoints:
            raise ValueError("No discovered API endpoints found. Run API discovery first.")

        if progress_cb:
            progress_cb(35, f"Building AI prompt from {len(endpoints)} endpoint(s)")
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
        )
        if progress_cb:
            progress_cb(55, "Generating structured backend API test cases via Gemini AI")
        raw_json = self.llm_client.generate_json(BACKEND_SYSTEM_PROMPT, user_prompt)
        if progress_cb:
            progress_cb(85, "Validating and saving generated test cases")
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
                module_type="backend",
                title=f"[{case.test_case_id}] {case.title}"[:255],
                description=case.description,
                category=case.category,
                severity=case.severity,
                target_identifier=target_id[:512],
                is_destructive=is_destructive,
                structured_definition=structured_def,
                expected_result=case.expected_result,
                approval_status="pending",
                version=1,
                created_by_ai=True,
            )
            self.db.add(record)
            stored.append(record)

        self.db.commit()
        for rec in stored:
            self.db.refresh(rec)
        return stored
