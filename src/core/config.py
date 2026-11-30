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
    API_V1_STR: str = "/v1"
    CORS_ORIGINS: list[str] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:5173",
    ]

    # Database (PostgreSQL)
    DATABASE_URL: str = "sqlite+aiosqlite:///./kathavaani.db"
    DATABASE_URL_UNPOOLED: str = ""

    # Clerk Authentication
    CLERK_SECRET_KEY: str = ""
    CLERK_PUBLISHABLE_KEY: str = ""
    CLERK_JWT_KEY: str = ""
    CLERK_AUTHORIZED_PARTIES: list[str] = []
    CLERK_WEBHOOK_SIGNING_SECRET: str = ""

    # AWS S3 Storage
    AWS_ACCESS_KEY_ID: str | None = None
    AWS_SECRET_ACCESS_KEY: str | None = None
    AWS_REGION: str = "ap-south-1"
    AWS_S3_BUCKET_NAME: str = "kathavaani-storage"
    AWS_S3_ENDPOINT_URL: str | None = None
    CLEANUP_WEBHOOK_SECRET: str = ""
    STALE_FILE_MAX_AGE_MINUTES: int = 60

    # Google Gemini AI
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-2.5-flash"
    GEMINI_TIMEOUT_SECONDS: float = 25.0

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
