from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    jwt_secret: str
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 30
    upload_dir: str = "/data/uploads"
    max_upload_size_mb: int = 10
    max_release_size_mb: int = 300
    release_admin_token: str = ""


settings = Settings()
