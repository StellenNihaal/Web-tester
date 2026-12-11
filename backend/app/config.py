from pathlib import Path
from typing import List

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
    CORS_ORIGINS: List[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    VAULT_MASTER_KEY: str = ""
    SECRET_KEY: str = ""
    STORAGE_DIR: str = str(ROOT_DIR / "storage")
    ALLOW_LOCAL_TARGETS: bool = False
    VIDEO_RECORDING_WIDTH: int = 1920
    VIDEO_RECORDING_HEIGHT: int = 1080
    ENABLE_VISUAL_INDICATORS: bool = True
    CAPTURE_STEP_SCREENSHOTS: bool = True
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
    DISABLE_VIDEO_FOR_SENSITIVE_SESSIONS: bool = True

    # AI (Gemini)
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-4-hydrogen"

    model_config = SettingsConfigDict(
        env_file=str(ROOT_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
