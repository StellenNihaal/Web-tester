"""An answer of the AI for somebody who is waiting for it.

The usual client gives a large model minutes, which writing tests needs and a conversation cannot stand. Here the
backup is asked as soon as the first AI is slow, and the first good answer counts.
"""
import logging
import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from typing import Callable

from app.security.redaction import redact_sensitive_data
from app.services import ai_models
from app.services.anthropic_client import ClaudeClient
from app.services.openai_client import OpenAIClient
from app.services.openrouter_client import OpenRouterClient
from app.services.test_generator import GeminiClient

logger = logging.getLogger(__name__)

PATIENCE_S = 6.0  # then the backup is asked too
LIMIT_S = 60.0
REMEMBER_S = 600.0  # so long the backup is asked first after the main AI was too slow


class QuickAI:
    _slow_until = 0.0

    def generate_json(self, system_prompt: str, user_prompt: str) -> str:
        if ai_models.chosen() is not None:
            return GeminiClient(timeout_s=LIMIT_S).generate_json(system_prompt, user_prompt)
        main, backup = GeminiClient(timeout_s=LIMIT_S), OpenRouterClient(timeout_s=LIMIT_S)
        asks: list[tuple[str, Callable[[str, str], str]]] = []
        if main.api_key:
            asks.append(("main", main._generate_with_gemini))
        if backup.api_key:
            asks.append(("backup", backup.generate_json))
        for name, last in (("OpenAI", OpenAIClient(timeout_s=LIMIT_S)), ("Claude", ClaudeClient(timeout_s=LIMIT_S))):
            if last.api_key:
                asks.append((name, last.generate_json))
        if not asks:
            raise ValueError("No AI is configured.")
        if time.monotonic() < max(QuickAI._slow_until, GeminiClient._paused_until):
            asks = [*(a for a in asks if a[0] != "main"), *(a for a in asks if a[0] == "main")]

        pool = ThreadPoolExecutor(max_workers=len(asks), thread_name_prefix="quick-answer")
        try:
            return self._first_good(pool, asks, system_prompt, user_prompt)
        finally:
            pool.shutdown(wait=False)  # a late answer is thrown away

    @staticmethod
    def _first_good(pool: ThreadPoolExecutor, asks: list, system_prompt: str, user_prompt: str) -> str:
        left = list(asks)
        running: dict[Future[str], str] = {}
        error: Exception | None = None
        while left or running:
            if left:
                name, ask = left.pop(0)
                running[pool.submit(ask, system_prompt, user_prompt)] = name
            done, _ = wait(running, timeout=PATIENCE_S if left else None, return_when=FIRST_COMPLETED)
            for future in done:
                name = running.pop(future)
                try:
                    answer = future.result()
                except Exception as exc:  # noqa: BLE001 - the other one may still answer
                    error = exc
                    logger.warning("The %s AI did not answer: %s", name, redact_sensitive_data(str(exc)))
                    continue
                if len(asks) > 1:
                    QuickAI._slow_until = time.monotonic() + REMEMBER_S if name != "main" else 0.0
                return answer
        raise error or RuntimeError("The AI did not answer.")
