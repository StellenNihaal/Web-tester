from pathlib import Path
from typing import List

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


ROOT_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Application settings loaded from environment variables and root .env."""

    APP_NAME: str = "Web Tester API"
    APP_ENV: str = "development"
    DEBUG: bool = True

    MYSQL_HOST: str = "127.0.0.1"
    MYSQL_PORT: int = 3306
    MYSQL_USER: str = "root"
    MYSQL_PASSWORD: str = ""
    MYSQL_DATABASE: str = "web_tester"
    DATABASE_URL: str = "mysql+pymysql://root:@127.0.0.1:3306/web_tester"

    REDIS_URL: str = "redis://127.0.0.1:6379/0"
    CORS_ORIGINS: List[str] = ["http://localhost:5173", "http://127.0.0.1:5173" , "http://192.168.1.33:5173"]

    VAULT_MASTER_KEY: str = ""
    SECRET_KEY: str = ""
    STORAGE_DIR: str = str(ROOT_DIR / "storage")
    ALLOW_LOCAL_TARGETS: bool = False
    # Folders of this computer whose code may be analysed, e.g. ["C:/xampp/htdocs"]. Every user of the dashboard can then
    # read the code in them. Empty: code can only be uploaded as a ZIP file.
    CODE_FOLDERS: List[str] = []
    # false: nobody can create an account from the login page. Use it when the dashboard can be reached from the internet.
    SIGNUP_OPEN: bool = True
    VIDEO_RECORDING_WIDTH: int = 1920
    VIDEO_RECORDING_HEIGHT: int = 1080
    ENABLE_VISUAL_INDICATORS: bool = True
    # How long a recorded test stands still around each action, so that a person can follow the video. 0: full speed.
    VIDEO_STEP_PAUSE_MS: int = 1000
    CAPTURE_STEP_SCREENSHOTS: bool = True
    # After each browser test the AI says whether the goal of the test was reached. One AI request per test.
    AI_RESULT_REVIEW: bool = True
    BROWSER_LAUNCH_TIMEOUT_MS: int = 30000
    NAVIGATION_TIMEOUT_MS: int = 45000
    ELEMENT_TIMEOUT_MS: int = 15000
    ACTION_TIMEOUT_MS: int = 15000
    ASSERTION_TIMEOUT_MS: int = 15000
    TEST_TIMEOUT_S: int = 180
    CRAWL_PAGE_TIMEOUT_MS: int = 60000
    MAX_NAVIGATION_RETRIES: int = 1
    MAX_TRANSIENT_STEP_RETRIES: int = 1
    MAX_CONCURRENT_CRAWL_JOBS: int = 2
    MAX_CONCURRENT_BROWSER_INSTANCES: int = 2
    MAX_CONCURRENT_PAGES_PER_CRAWL: int = 1
    MAX_CONCURRENT_EXECUTIONS: int = 2
    MAX_BROWSER_CONTEXTS_PER_WORKER: int = 2
    WORKER_MAX_MEMORY_PER_CHILD_KB: int = 524288
    MAX_EXECUTION_DURATION_S: int = 600
    JOB_HEARTBEAT_INTERVAL_S: int = 15
    STALE_JOB_TIMEOUT_S: int = 120
    TRACE_CAPTURE_SNAPSHOTS: bool = False
    # false: signed-in tests are recorded as well (password fields stay masked, other data on the page is visible)
    DISABLE_VIDEO_FOR_SENSITIVE_SESSIONS: bool = True

    # AI (Gemini)
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-4-hydrogen"
    # Further Gemini models that a project can choose, separated by commas
    GEMINI_MORE_MODELS: str = "gemini-4-carbon,gemini-3.8-flash"
    # Second AI service for when Gemini fails or its limit is reached. Off while the key is empty.
    OPENROUTER_API_KEY: str = ""
    OPENROUTER_MODEL: str = "google/gemini-4-hydrogen"
    # OpenAI. A project can choose one of these models; the first one is also the last backup of "Automatic".
    OPENAI_API_KEY: str = ""
    OPENAI_MODELS: str = "gpt-6.2-sol,gpt-6-luna,gpt-6.3-astra"
    # Claude, by Anthropic: the same, asked after OpenAI in "Automatic".
    ANTHROPIC_API_KEY: str = ""
    ANTHROPIC_MODELS: str = "claude-opus-5-6,claude-fable-5-2,claude-haiku-5-5"

    # RAG / Knowledge Intelligence Engine
    RAG_ENABLED: bool = False
    GEMINI_EMBEDDING_MODEL: str = "gemini-embedding-001"
    RAG_EMBEDDING_DIMENSIONS: int = 3072
    RAG_EMBEDDING_BATCH_SIZE: int = 16
    QDRANT_URL: str = "http://127.0.0.1:6333"
    QDRANT_API_KEY: str = ""
    QDRANT_COLLECTION_NAME: str = "qa_knowledge_chunks"
    RAG_VECTOR_TOP_K: int = 12
    RAG_BM25_TOP_K: int = 12
    RAG_FINAL_TOP_K: int = 5
    RAG_RRF_K: int = 60
    RAG_MIN_RELEVANCE_SCORE: float = 0.005
    RAG_MAX_CONTEXT_CHARS: int = 6000
    RAG_RETRIEVAL_TIMEOUT_S: float = 10.0
    RAG_SCOPE_WEIGHT: float = 0.005
    RAG_CATEGORY_WEIGHT: float = 0.004
    RAG_TRUST_WEIGHT: float = 0.003

    @field_validator("RAG_VECTOR_TOP_K", "RAG_BM25_TOP_K")
    @classmethod
    def _validate_candidate_top_k(cls, v: int) -> int:
        if v < 1 or v > 100:
            raise ValueError("RAG candidate top_k must be between 1 and 100.")
        return v

    @field_validator("RAG_FINAL_TOP_K")
    @classmethod
    def _validate_final_top_k(cls, v: int) -> int:
        if v < 1 or v > 25:
            raise ValueError("RAG_FINAL_TOP_K must be between 1 and 25.")
        return v

    @field_validator("RAG_RRF_K")
    @classmethod
    def _validate_rrf_k(cls, v: int) -> int:
        if v < 1 or v > 1000:
            raise ValueError("RAG_RRF_K must be between 1 and 1000.")
        return v

    @field_validator("RAG_MIN_RELEVANCE_SCORE")
    @classmethod
    def _validate_min_rel(cls, v: float) -> float:
        if v < 0.0 or v > 1.0:
            raise ValueError("RAG_MIN_RELEVANCE_SCORE must be between 0.0 and 1.0.")
        return v

    @field_validator("RAG_MAX_CONTEXT_CHARS")
    @classmethod
    def _validate_max_ctx(cls, v: int) -> int:
        if v < 200 or v > 30000:
            raise ValueError("RAG_MAX_CONTEXT_CHARS must be between 200 and 30000.")
        return v

    @field_validator("RAG_RETRIEVAL_TIMEOUT_S")
    @classmethod
    def _validate_retrieval_timeout(cls, v: float) -> float:
        if v < 0.5 or v > 60.0:
            raise ValueError("RAG_RETRIEVAL_TIMEOUT_S must be between 0.5 and 60.0.")
        return v

    @field_validator("RAG_EMBEDDING_DIMENSIONS")
    @classmethod
    def _validate_embedding_dimensions(cls, v: int) -> int:
        if v < 64 or v > 4096:
            raise ValueError("RAG_EMBEDDING_DIMENSIONS must be between 64 and 4096.")
        return v

    @field_validator("RAG_EMBEDDING_BATCH_SIZE")
    @classmethod
    def _validate_embedding_batch_size(cls, v: int) -> int:
        if v < 1 or v > 100:
            raise ValueError("RAG_EMBEDDING_BATCH_SIZE must be between 1 and 100.")
        return v

    @field_validator("GEMINI_EMBEDDING_MODEL", "QDRANT_COLLECTION_NAME")
    @classmethod
    def _validate_non_empty_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Setting must not be empty.")
        return cleaned

    @field_validator("QDRANT_URL")
    @classmethod
    def _validate_qdrant_url(cls, v: str) -> str:
        cleaned = v.strip().rstrip("/")
        if not (cleaned.startswith("http://") or cleaned.startswith("https://")):
            raise ValueError("QDRANT_URL must use http:// or https:// scheme.")
        return cleaned

    model_config = SettingsConfigDict(
        env_file=str(ROOT_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
