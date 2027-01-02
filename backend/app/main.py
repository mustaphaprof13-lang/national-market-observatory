from urllib.parse import parse_qs, urlsplit
import secrets

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.core.config import settings
from app.core.rate_limit import AuthRateLimitMiddleware
from app.db.session import engine, Base
from app import models
from app.api.routes.products import router as catalog_router
from app.api.routes.variants import router as variants_router
from app.api.routes.batches import router as traceability_router
from app.api.routes.organizations import router as organizations_router
from app.api.routes.accreditations import router as accreditations_router
from app.api.routes.auth import router as auth_router
from app.api.routes.admin_reviews import router as admin_reviews_router
from app.api.routes.account_recovery import router as account_recovery_router


def _is_https_origin(value: str) -> bool:
    try:
        parsed = urlsplit(value.strip())
        return (
            parsed.scheme == "https"
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
            and parsed.path in ("", "/")
            and not parsed.query
            and not parsed.fragment
            and (parsed.port is None or 1 <= parsed.port <= 65535)
        )
    except ValueError:
        return False


def _is_https_service_endpoint(value: str) -> bool:
    """Accept an HTTPS service URL without embedded credentials or URL parameters."""
    try:
        parsed = urlsplit(value.strip())
        return (
            parsed.scheme == "https"
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
            and not parsed.query
            and not parsed.fragment
            and (parsed.port is None or 1 <= parsed.port <= 65535)
        )
    except ValueError:
        return False


def _local_service_host(host: str | None) -> bool:
    return (host or "").lower().rstrip(".") in {"db", "redis", "localhost", "127.0.0.1", "::1"}


def validate_production_settings():
    """Fail closed when production is configured with insecure or local defaults."""
    if settings.app_env.lower() != "production":
        return

    problems = []
    database = urlsplit(settings.database_url)
    if not database.hostname:
        problems.append("DATABASE_URL must contain a valid database host")
    elif not _local_service_host(database.hostname):
        sslmodes = parse_qs(database.query, keep_blank_values=True).get("sslmode", [])
        if not sslmodes or sslmodes[-1].lower() not in {"require", "verify-ca", "verify-full"}:
            problems.append("Remote DATABASE_URL must set sslmode=require, verify-ca or verify-full")

    redis = urlsplit(settings.redis_url or "")
    if not redis.hostname or redis.scheme not in {"redis", "rediss"}:
        problems.append("REDIS_URL must be a valid redis:// or rediss:// URL")
    elif not _local_service_host(redis.hostname) and redis.scheme != "rediss":
        problems.append("Remote REDIS_URL must use rediss:// TLS")
    if len(settings.secret_key) < 32:
        problems.append("SECRET_KEY must contain at least 32 characters")
    if not settings.admin_api_key or len(settings.admin_api_key) < 32:
        problems.append("ADMIN_API_KEY must be a separate key of at least 32 characters")
    elif secrets.compare_digest(settings.admin_api_key, settings.secret_key):
        problems.append("ADMIN_API_KEY must differ from SECRET_KEY")
    if not _is_https_origin(settings.account_action_base_url):
        problems.append("ACCOUNT_ACTION_BASE_URL must be an HTTPS origin without a path, query or fragment")
    if not all([settings.smtp_host, settings.smtp_username, settings.smtp_password, settings.smtp_from]):
        problems.append("SMTP_HOST, SMTP_USERNAME, SMTP_PASSWORD and SMTP_FROM are required")
    if not settings.smtp_starttls:
        problems.append("SMTP_STARTTLS must be enabled in production to protect mail credentials and message contents")
    if not settings.redis_url:
        problems.append("REDIS_URL is required for shared production rate limiting")
    cors_origins = [origin.strip() for origin in settings.cors_origins.split(",") if origin.strip()]
    if not cors_origins or any(not _is_https_origin(origin) for origin in cors_origins):
        problems.append("CORS_ORIGINS must contain only exact HTTPS origins (no wildcard or paths)")
    if not all([settings.evidence_s3_bucket, settings.evidence_s3_access_key, settings.evidence_s3_secret_key]):
        problems.append("EVIDENCE_S3_BUCKET, EVIDENCE_S3_ACCESS_KEY and EVIDENCE_S3_SECRET_KEY are required")
    if settings.evidence_s3_endpoint_url and not _is_https_service_endpoint(settings.evidence_s3_endpoint_url):
        problems.append("EVIDENCE_S3_ENDPOINT_URL must use HTTPS and must not contain credentials, query or fragment")
    if not settings.evidence_clamav_host:
        problems.append("EVIDENCE_CLAMAV_HOST is required for malware scanning")
    if problems:
        raise RuntimeError("Unsafe production configuration: " + "; ".join(problems))


production = settings.app_env.lower() == "production"
app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    description="المرصد الوطني للسوق الجزائرية",
    docs_url=None if production else "/docs",
    redoc_url=None if production else "/redoc",
    openapi_url=None if production else "/openapi.json",
)
app.add_middleware(AuthRateLimitMiddleware, limit=settings.auth_rate_limit, admin_limit=settings.admin_rate_limit, window_seconds=60, redis_url=settings.redis_url)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in settings.cors_origins.split(",") if origin.strip()],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Admin-Key"],
    max_age=600,
)


@app.on_event("startup")
def initialize_application():
    validate_production_settings()
    # Production databases are managed by Alembic deployment migrations.
    # create_all remains a convenient bootstrap only for development/test.
    if not production:
        Base.metadata.create_all(bind=engine)


app.include_router(catalog_router)
app.include_router(variants_router)
app.include_router(traceability_router)
app.include_router(organizations_router)
app.include_router(accreditations_router)
app.include_router(auth_router)
app.include_router(admin_reviews_router)
app.include_router(account_recovery_router)


@app.get("/health", tags=["System"])
def health_check():
    return {
        "success": True,
        "data": {"status": "ok"},
        "meta": {"version": "v1"}
    }


@app.get("/", tags=["System"])
def root():
    return {
        "name": settings.app_name,
        "message": "مرحبا بك في النواة التقنية للمرصد الوطني للسوق الجزائرية",
        "docs": "/docs" if not production else None,
    }
