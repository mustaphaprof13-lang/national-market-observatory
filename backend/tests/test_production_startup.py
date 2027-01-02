import pytest

from app.core.config import settings
from app.main import validate_production_settings


def test_production_configuration_rejects_short_secrets(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "secret_key", "short")
    monkeypatch.setattr(settings, "admin_api_key", "also-short")
    monkeypatch.setattr(settings, "account_action_base_url", "http://localhost:8000")
    monkeypatch.setattr(settings, "smtp_host", None)
    monkeypatch.setattr(settings, "smtp_username", None)
    monkeypatch.setattr(settings, "smtp_password", None)
    monkeypatch.setattr(settings, "smtp_from", None)
    monkeypatch.setattr(settings, "redis_url", None)
    monkeypatch.setattr(settings, "cors_origins", "")

    with pytest.raises(RuntimeError, match="Unsafe production configuration"):
        validate_production_settings()


def test_production_configuration_accepts_secure_values(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "secret_key", "s" * 48)
    monkeypatch.setattr(settings, "admin_api_key", "a" * 48)
    monkeypatch.setattr(settings, "account_action_base_url", "https://observatory.example")
    monkeypatch.setattr(settings, "smtp_host", "smtp.example")
    monkeypatch.setattr(settings, "smtp_username", "mailer")
    monkeypatch.setattr(settings, "smtp_password", "mail-secret")
    monkeypatch.setattr(settings, "smtp_from", "accounts@example")
    monkeypatch.setattr(settings, "redis_url", "redis://redis:6379/0")
    monkeypatch.setattr(settings, "cors_origins", "https://portal.example.dz,https://www.example.dz")
    monkeypatch.setattr(settings, "evidence_s3_bucket", "private-evidence")
    monkeypatch.setattr(settings, "evidence_s3_access_key", "storage-access")
    monkeypatch.setattr(settings, "evidence_s3_secret_key", "storage-secret")
    monkeypatch.setattr(settings, "evidence_s3_endpoint_url", "https://s3.example.com")
    monkeypatch.setattr(settings, "evidence_clamav_host", "clamav.internal")

    validate_production_settings()


def test_nonproduction_does_not_require_production_secrets(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "test")
    monkeypatch.setattr(settings, "admin_api_key", None)
    monkeypatch.setattr(settings, "smtp_host", None)

    validate_production_settings()


@pytest.mark.parametrize(
    "cors_origins",
    ["*", "https://portal.example.dz,http://insecure.example.dz", "https://portal.example.dz/untrusted-path"],
)
def test_production_configuration_rejects_unsafe_cors_origins(monkeypatch, cors_origins):
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "secret_key", "s" * 48)
    monkeypatch.setattr(settings, "admin_api_key", "a" * 48)
    monkeypatch.setattr(settings, "account_action_base_url", "https://portal.example.dz")
    monkeypatch.setattr(settings, "smtp_host", "smtp.example")
    monkeypatch.setattr(settings, "smtp_username", "mailer")
    monkeypatch.setattr(settings, "smtp_password", "mail-secret")
    monkeypatch.setattr(settings, "smtp_from", "accounts@example")
    monkeypatch.setattr(settings, "redis_url", "redis://redis:6379/0")
    monkeypatch.setattr(settings, "cors_origins", cors_origins)
    monkeypatch.setattr(settings, "evidence_s3_bucket", "private-evidence")
    monkeypatch.setattr(settings, "evidence_s3_access_key", "storage-access")
    monkeypatch.setattr(settings, "evidence_s3_secret_key", "storage-secret")
    monkeypatch.setattr(settings, "evidence_clamav_host", "clamav.internal")

    with pytest.raises(RuntimeError, match="CORS_ORIGINS"):
        validate_production_settings()


def test_production_configuration_rejects_insecure_evidence_storage_endpoint(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "secret_key", "s" * 48)
    monkeypatch.setattr(settings, "admin_api_key", "a" * 48)
    monkeypatch.setattr(settings, "account_action_base_url", "https://observatory.example")
    monkeypatch.setattr(settings, "smtp_host", "smtp.example")
    monkeypatch.setattr(settings, "smtp_username", "mailer")
    monkeypatch.setattr(settings, "smtp_password", "mail-secret")
    monkeypatch.setattr(settings, "smtp_from", "accounts@example")
    monkeypatch.setattr(settings, "redis_url", "redis://redis:6379/0")
    monkeypatch.setattr(settings, "cors_origins", "https://portal.example.dz")
    monkeypatch.setattr(settings, "evidence_s3_bucket", "private-evidence")
    monkeypatch.setattr(settings, "evidence_s3_access_key", "storage-access")
    monkeypatch.setattr(settings, "evidence_s3_secret_key", "storage-secret")
    monkeypatch.setattr(settings, "evidence_s3_endpoint_url", "http://s3.internal")
    monkeypatch.setattr(settings, "evidence_clamav_host", "clamav.internal")

    with pytest.raises(RuntimeError, match="EVIDENCE_S3_ENDPOINT_URL"):
        validate_production_settings()


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://user:secret@s3.example.com",
        "https://s3.example.com?insecure=true",
        "https://s3.example.com#fragment",
    ],
)
def test_production_configuration_rejects_evidence_endpoint_credentials_and_parameters(monkeypatch, endpoint):
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "secret_key", "s" * 48)
    monkeypatch.setattr(settings, "admin_api_key", "a" * 48)
    monkeypatch.setattr(settings, "account_action_base_url", "https://observatory.example")
    monkeypatch.setattr(settings, "smtp_host", "smtp.example")
    monkeypatch.setattr(settings, "smtp_username", "mailer")
    monkeypatch.setattr(settings, "smtp_password", "mail-secret")
    monkeypatch.setattr(settings, "smtp_from", "accounts@example")
    monkeypatch.setattr(settings, "redis_url", "redis://redis:6379/0")
    monkeypatch.setattr(settings, "cors_origins", "https://portal.example.dz")
    monkeypatch.setattr(settings, "evidence_s3_bucket", "private-evidence")
    monkeypatch.setattr(settings, "evidence_s3_access_key", "storage-access")
    monkeypatch.setattr(settings, "evidence_s3_secret_key", "storage-secret")
    monkeypatch.setattr(settings, "evidence_s3_endpoint_url", endpoint)
    monkeypatch.setattr(settings, "evidence_clamav_host", "clamav.internal")

    with pytest.raises(RuntimeError, match="EVIDENCE_S3_ENDPOINT_URL"):
        validate_production_settings()



def test_production_configuration_rejects_disabled_smtp_starttls(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "secret_key", "s" * 48)
    monkeypatch.setattr(settings, "admin_api_key", "a" * 48)
    monkeypatch.setattr(settings, "account_action_base_url", "https://portal.example.dz")
    monkeypatch.setattr(settings, "smtp_host", "smtp.example")
    monkeypatch.setattr(settings, "smtp_username", "mailer")
    monkeypatch.setattr(settings, "smtp_password", "mail-secret")
    monkeypatch.setattr(settings, "smtp_from", "accounts@example")
    monkeypatch.setattr(settings, "smtp_starttls", False)
    monkeypatch.setattr(settings, "redis_url", "redis://redis:6379/0")
    monkeypatch.setattr(settings, "cors_origins", "https://portal.example.dz")
    monkeypatch.setattr(settings, "evidence_s3_bucket", "private-evidence")
    monkeypatch.setattr(settings, "evidence_s3_access_key", "storage-access")
    monkeypatch.setattr(settings, "evidence_s3_secret_key", "storage-secret")
    monkeypatch.setattr(settings, "evidence_s3_endpoint_url", "https://s3.example.com")
    monkeypatch.setattr(settings, "evidence_clamav_host", "clamav.internal")

    with pytest.raises(RuntimeError, match="SMTP_STARTTLS must be enabled"):
        validate_production_settings()
