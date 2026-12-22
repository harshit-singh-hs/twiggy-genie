from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Values come from environment variables, or from .env on a laptop."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)

    database_url: str = "sqlite:///./twiggy.db"
    gemini_api_key: str = ""
    groq_api_key: str = ""

    # Vercel sets this to the live domain. Genie uses it to reach our own MCP server.
    vercel_project_production_url: str = ""
    local_url: str = "http://127.0.0.1:8000"

    token_days: int = 30
    confirmation_minutes: int = 10
    high_value_limit: int = 2000

    @property
    def mcp_url(self) -> str:
        live = self.vercel_project_production_url
        return (f"https://{live}" if live else self.local_url) + "/mcp"


settings = Settings()
