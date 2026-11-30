import logging
from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlmodel import SQLModel

from src.core.config import settings
from src.core.errors import DependencyUnavailable

logger = logging.getLogger(__name__)

engine_kwargs: dict = {
    "echo": settings.DEBUG and settings.ENV == "development",
    "future": True,
}

# If connecting to PostgreSQL, configure connection pool
if settings.DATABASE_URL.startswith("postgresql+asyncpg"):
    engine_kwargs.update(
        {
            "pool_pre_ping": True,
            "pool_size": 10,
            "max_overflow": 20,
        }
    )


def _init_database_engine() -> tuple[
    AsyncEngine | None, async_sessionmaker[AsyncSession] | None, str | None
]:
    try:
        created_engine = create_async_engine(settings.DATABASE_URL, **engine_kwargs)
        session_factory = async_sessionmaker(
            bind=created_engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autocommit=False,
            autoflush=False,
        )
        return created_engine, session_factory, None
    except Exception as exc:
        init_error = f"{type(exc).__name__}: {exc}"
        logger.error(
            "Database engine initialization failed (%s). Set DATABASE_URL to a configured database (e.g. postgresql+asyncpg://...) or install the required driver.",
            init_error,
        )
        return None, None, init_error


engine, async_session_factory, _db_init_error = _init_database_engine()


def log_database_status() -> None:
    """Logs a startup error when the database engine could not be initialized."""
    if _db_init_error is None:
        return
    message = (
        f"Database unavailable at startup ({_db_init_error}). "
        "Set DATABASE_URL to a PostgreSQL connection string or install the required driver; "
        "database-backed endpoints will return 503."
    )
    logger.error(message)
    logging.getLogger("uvicorn.error").error(message)


async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    """Dependency that provides an asynchronous database session."""
    if async_session_factory is None:
        logger.error(
            "Database session requested while database is unavailable (%s).",
            _db_init_error or "uninitialized",
        )
        raise DependencyUnavailable(
            "Database service is temporarily unavailable.",
            context={"reason": _db_init_error},
        )

    async with async_session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


async def init_db_schema() -> None:
    """Creates database tables directly (used primarily for automated test suites)."""
    if engine is None:
        raise DependencyUnavailable(
            "Database service is temporarily unavailable.",
            context={"reason": _db_init_error},
        )
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
