import urllib.parse
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    ENV: str = "production"
    DEBUG: bool = False
    API_V1_STR: str = "/api/v1"
    CORS_ORIGINS: list[str] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:5173",
    ]

    # Database (PostgreSQL)
    DATABASE_URL: str = "sqlite+aiosqlite:///./kathavaani.db"
    DATABASE_URL_UNPOOLED: str = ""

    @field_validator("DEBUG", mode="before")
    @classmethod
    def parse_debug(cls, v: object) -> bool:
        if isinstance(v, bool):
            return v
        if isinstance(v, str):
            return v.lower() in ("1", "true", "yes", "on", "t")
        return bool(v)

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def assemble_db_connection(cls, v: str | None) -> str:
        if v is None or v == "":
            return "sqlite+aiosqlite:///./kathavaani.db"
        return cls._normalize_async_db_url(v)

    @field_validator("DATABASE_URL_UNPOOLED", mode="before")
    @classmethod
    def assemble_unpooled_db_connection(cls, v: str | None) -> str:
        if v is None or v == "":
            return ""
        return cls._normalize_async_db_url(v)

    @staticmethod
    def _normalize_async_db_url(url: str) -> str:
        if url.startswith("postgres://"):
            url = url.replace("postgres://", "postgresql+asyncpg://", 1)
        elif url.startswith("postgresql://") and not url.startswith(
            "postgresql+asyncpg://"
        ):
            url = url.replace("postgresql://", "postgresql+asyncpg://", 1)

        # Normalize asyncpg query parameters: asyncpg does not accept 'sslmode' or 'channel_binding'
        if "postgresql+asyncpg://" in url:
            parsed = urllib.parse.urlsplit(url)
            query = urllib.parse.parse_qs(parsed.query)
            needs_ssl = "sslmode" in query or "ssl" in query
            query.pop("sslmode", None)
            query.pop("channel_binding", None)
            if needs_ssl:
                query["ssl"] = ["require"]
            new_query = urllib.parse.urlencode(query, doseq=True)
            url = urllib.parse.urlunsplit(
                (parsed.scheme, parsed.netloc, parsed.path, new_query, parsed.fragment)
            )

        return url


settings = Settings()


def get_settings() -> Settings:
    """Returns the singleton settings instance."""
    return settings
