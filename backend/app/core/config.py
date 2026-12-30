from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "المرصد الوطني للسوق الجزائرية"
    app_env: str = "development"
    database_url: str
    secret_key: str
    admin_api_key: str | None = None
    auth_rate_limit: int = Field(default=10, ge=1)
    admin_rate_limit: int = Field(default=30, ge=1)
    redis_url: str | None = None
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_from: str | None = None
    smtp_starttls: bool = True
    account_action_base_url: str = "http://localhost:8000"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    evidence_s3_endpoint_url: str | None = None
    evidence_s3_bucket: str | None = None
    evidence_s3_region: str = "us-east-1"
    evidence_s3_access_key: str | None = None
    evidence_s3_secret_key: str | None = None
    evidence_clamav_host: str | None = None
    evidence_clamav_port: int = 3310

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

settings = Settings()
