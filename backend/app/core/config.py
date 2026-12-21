from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "المرصد الوطني للسوق الجزائرية"
    app_env: str = "development"
    database_url: str
    secret_key: str
    admin_api_key: str | None = None
    auth_rate_limit: int = 10

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()
