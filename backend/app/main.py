import logging

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.ai_models import router as ai_models_router
from app.api.auth import router as auth_router
from app.api.authentication import router as authentication_router
from app.api.backend_tests import router as backend_tests_router
from app.api.chat import router as chat_router
from app.api.ci import router as ci_router
from app.api.environments import router as environments_router
from app.api.code_analysis import router as code_analysis_router
from app.api.frontend_tests import router as frontend_tests_router
from app.api.jobs import router as jobs_router
from app.api.live_login import router as live_login_router
from app.api.project_home import router as project_home_router
from app.api.projects import router as projects_router
from app.api.reports import router as reports_router
from app.api.runs import router as runs_router
from app.api.schedules import router as schedules_router
from app.api.seo import router as seo_router
from app.api.test_cases import router as test_cases_router
from app.api.batch_results import router as batch_results_router
from app.config import settings
from app.database.session import SessionLocal, check_database_connection
from app.schemas.common import ErrorDetail, ErrorResponse, HealthResponse
from app.security.credential_vault import SecretRedactionFilter
from app.security.execution_policy import ExecutionPolicyError
from app.security.target_validation import TargetValidationError
from app.services.test_validator import TestValidationError
from app.services.worker_status import worker_is_running

logging.getLogger().addFilter(SecretRedactionFilter())
logger = logging.getLogger(__name__)

app = FastAPI(
    title=settings.APP_NAME,
    version="0.1.0",
    docs_url="/docs",
    redoc_url="/redoc",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response


app.include_router(auth_router)
app.include_router(projects_router)
app.include_router(project_home_router)
app.include_router(frontend_tests_router)
app.include_router(backend_tests_router)
app.include_router(authentication_router)
app.include_router(test_cases_router)
app.include_router(runs_router)
app.include_router(batch_results_router)
app.include_router(reports_router)
app.include_router(jobs_router)
app.include_router(seo_router)
app.include_router(code_analysis_router)
app.include_router(chat_router)
app.include_router(schedules_router)
app.include_router(live_login_router)
app.include_router(ci_router)
app.include_router(environments_router)
app.include_router(ai_models_router)


@app.exception_handler(PermissionError)
async def permission_error_handler(request: Request, exc: PermissionError) -> JSONResponse:
    payload = ErrorResponse(
        error=ErrorDetail(
            code="EXECUTION_POLICY_ERROR" if isinstance(exc, ExecutionPolicyError) else "APPROVAL_REQUIRED",
            message=str(exc),
            details=[],
        )
    )
    return JSONResponse(status_code=status.HTTP_409_CONFLICT, content=payload.model_dump())


@app.exception_handler(TargetValidationError)
async def target_validation_exception_handler(
    request: Request, exc: TargetValidationError
) -> JSONResponse:
    payload = ErrorResponse(
        error=ErrorDetail(
            code="TARGET_VALIDATION_ERROR",
            message=str(exc),
            details=[],
        )
    )
    return JSONResponse(
        status_code=status.HTTP_400_BAD_REQUEST,
        content=payload.model_dump(),
    )


@app.exception_handler(TestValidationError)
async def test_validation_exception_handler(
    request: Request, exc: TestValidationError
) -> JSONResponse:
    payload = ErrorResponse(
        error=ErrorDetail(
            code="AI_TEST_VALIDATION_ERROR",
            message=str(exc),
            details=[],
        )
    )
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content=payload.model_dump(),
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    payload = ErrorResponse(
        error=ErrorDetail(
            code="VALIDATION_ERROR",
            message="Request validation failed",
            # Without what was typed: it may be a password. An error of a custom check holds an exception object.
            details=jsonable_encoder([{k: v for k, v in e.items() if k != "input"} for e in exc.errors()]),
        )
    )
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content=payload.model_dump(),
    )


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(
    request: Request, exc: StarletteHTTPException
) -> JSONResponse:
    payload = ErrorResponse(
        error=ErrorDetail(
            code="HTTP_ERROR",
            message=str(exc.detail),
            details=[],
        )
    )
    return JSONResponse(status_code=exc.status_code, content=payload.model_dump())


@app.exception_handler(SQLAlchemyError)
async def sqlalchemy_exception_handler(
    request: Request, exc: SQLAlchemyError
) -> JSONResponse:
    logger.exception("Database error on %s %s", request.method, request.url.path)
    payload = ErrorResponse(
        error=ErrorDetail(
            code="DATABASE_ERROR",
            message="A database error occurred.",
            details=[],
        )
    )
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content=payload.model_dump(),
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    payload = ErrorResponse(
        error=ErrorDetail(
            code="INTERNAL_SERVER_ERROR",
            message="An unexpected internal error occurred.",
            details=[],
        )
    )
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content=payload.model_dump(),
    )


@app.get("/")
def read_root() -> dict[str, str]:
    return {"message": f"{settings.APP_NAME} is running"}


@app.get("/health", response_model=HealthResponse)
def health_check() -> JSONResponse:
    """Verify API, MySQL, Redis, Celery, artifact storage, and Playwright availability."""
    from pathlib import Path
    import redis

    components: dict[str, str] = {}
    # Storage check
    try:
        storage_root = Path(settings.STORAGE_DIR).resolve()
        storage_root.mkdir(parents=True, exist_ok=True)
        components["storage"] = "writable" if storage_root.exists() else "unavailable"
    except Exception:
        components["storage"] = "unavailable"

    # Redis check
    try:
        r = redis.from_url(settings.REDIS_URL, socket_connect_timeout=1.0, socket_timeout=1.0)
        components["redis"] = "connected" if r.ping() else "unavailable"
    except Exception:
        components["redis"] = "unavailable"

    # A running worker. "unknown": Redis works, but does not tell who waits on it.
    if components["redis"] == "connected":
        try:
            with SessionLocal() as db:
                components["celery"] = "connected" if worker_is_running(r, db) else "no_workers_or_unavailable"
        except Exception:
            components["celery"] = "unknown"
    else:
        components["celery"] = "unavailable"

    # Playwright package availability check
    try:
        import playwright  # noqa: F401

        components["playwright"] = "available"
    except Exception:
        components["playwright"] = "unavailable"

    try:
        check_database_connection()
        components["database"] = "connected"
        body = HealthResponse(
            status="ok",
            app_name=settings.APP_NAME,
            environment=settings.APP_ENV,
            database="connected",
            components=components,
        )
        return JSONResponse(status_code=status.HTTP_200_OK, content=body.model_dump())
    except Exception:
        logger.exception("Health check failed: database unreachable")
        components["database"] = "disconnected"
        body = HealthResponse(
            status="degraded",
            app_name=settings.APP_NAME,
            environment=settings.APP_ENV,
            database="disconnected",
            components=components,
            error="Unable to connect to MySQL database.",
        )
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=body.model_dump(),
        )
