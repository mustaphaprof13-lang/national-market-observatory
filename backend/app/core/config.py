from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "المرصد الوطني للسوق الجزائرية"
    app_env: str = "development"
    database_url: str
    secret_key: str
    admin_api_key: str | None = None
    auth_rate_limit: int = 10
    redis_url: str | None = None
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_from: str | None = None
    smtp_starttls: bool = True
    account_action_base_url: str = "http://localhost:8000"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    
settings = Settings()
