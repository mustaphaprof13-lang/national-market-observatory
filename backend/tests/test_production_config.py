import pytest
from pydantic import ValidationError

from app.core.config import Settings, settings
from app.main import validate_production_settings


def configure_valid_production(monkeypatch, *, admin_key: str):
    values = {
        "app_env": "production",
        "secret_key": "s" * 48,
        "admin_api_key": admin_key,
        "account_action_base_url": "https://portal.example.dz",
        "smtp_host": "smtp.example.dz",
        "smtp_username": "nmo",
        "smtp_password": "smtp-password",
        "smtp_from": "noreply@example.dz",
        "database_url": "postgresql+psycopg://nmo:password@db:5432/nmo",
        "redis_url": "rediss://redis.example.dz:6379/0",
        "cors_origins": "https://portal.example.dz",
        "evidence_s3_bucket": "nmo-evidence",
        "evidence_s3_access_key": "access-key",
        "evidence_s3_secret_key": "storage-secret",
        "evidence_s3_endpoint_url": "https://s3.example.dz",
        "evidence_clamav_host": "clamav",
    }
    for name, value in values.items():
        monkeypatch.setattr(settings, name, value)


def test_production_rejects_reusing_jwt_signing_key_for_admin(monkeypatch):
    shared_key = "s" * 48
    configure_valid_production(monkeypatch, admin_key=shared_key)

    with pytest.raises(RuntimeError, match="ADMIN_API_KEY must differ from SECRET_KEY"):
        validate_production_settings()


def test_production_accepts_distinct_signing_and_admin_keys(monkeypatch):
    configure_valid_production(monkeypatch, admin_key="a" * 48)

    validate_production_settings()


@pytest.mark.parametrize("field", ["auth_rate_limit", "admin_rate_limit"])
@pytest.mark.parametrize("invalid_value", [0, -1])
def test_rate_limit_settings_must_be_positive(field, invalid_value):
    with pytest.raises(ValidationError):
        Settings(
            database_url="postgresql://localhost/test",
            secret_key="test-secret",
            **{field: invalid_value},
        )


def test_rate_limit_settings_accept_positive_values():
    configured = Settings(
        database_url="postgresql://localhost/test",
        secret_key="test-secret",
        auth_rate_limit=1,
        admin_rate_limit=1,
    )

    assert configured.auth_rate_limit == 1
    assert configured.admin_rate_limit == 1



def test_production_rejects_remote_database_without_tls(monkeypatch):
    configure_valid_production(monkeypatch, admin_key="a" * 48)
    monkeypatch.setattr(settings, "database_url", "postgresql+psycopg://nmo:password@db.example.dz:5432/nmo")

    with pytest.raises(RuntimeError, match="Remote DATABASE_URL must set sslmode"):
        validate_production_settings()


@pytest.mark.parametrize("sslmode", ["require", "verify-ca", "verify-full"])
def test_production_accepts_remote_database_with_tls(monkeypatch, sslmode):
    configure_valid_production(monkeypatch, admin_key="a" * 48)
    monkeypatch.setattr(
        settings,
        "database_url",
        f"postgresql+psycopg://nmo:password@db.example.dz:5432/nmo?sslmode={sslmode}",
    )

    validate_production_settings()


def test_production_rejects_remote_redis_without_tls(monkeypatch):
    configure_valid_production(monkeypatch, admin_key="a" * 48)
    monkeypatch.setattr(settings, "redis_url", "redis://redis.example.dz:6379/0")

    with pytest.raises(RuntimeError, match="Remote REDIS_URL must use rediss"):
        validate_production_settings()


def test_production_accepts_local_compose_data_services_without_tls(monkeypatch):
    configure_valid_production(monkeypatch, admin_key="a" * 48)
    monkeypatch.setattr(settings, "redis_url", "redis://redis:6379/0")

    validate_production_settings()
