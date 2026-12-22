from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Values come from environment variables, or from .env on a laptop."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)

    database_url: str = "sqlite:///./twiggy.db"
    gemini_api_key: str = ""
    groq_api_key: str = ""

    token_days: int = 30
    confirmation_minutes: int = 10
    high_value_limit: int = 2000


settings = Settings()
