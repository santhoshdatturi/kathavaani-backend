import os
from collections.abc import AsyncGenerator
from unittest.mock import AsyncMock

os.environ.setdefault("ENV", "test")

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel
from sqlmodel.pool import StaticPool

import src.models  # noqa: F401
from src.infrastructure.database import get_db_session
from src.infrastructure.storage import operations as storage_ops
from src.main import app as fastapi_app

TEST_DATABASE_URL = "sqlite+aiosqlite:///:memory:"

test_engine = create_async_engine(
    TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)


@event.listens_for(test_engine.sync_engine, "connect")
def _enable_sqlite_fk(dbapi_connection, _connection_record) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


test_async_session_factory = async_sessionmaker(
    bind=test_engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)


@pytest.fixture(autouse=True)
async def setup_test_db() -> AsyncGenerator[None, None]:
    async with test_engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
    yield
    async with test_engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.drop_all)


@pytest.fixture
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    async with test_async_session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


@pytest.fixture
async def client() -> AsyncGenerator[AsyncClient, None]:
    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with test_async_session_factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise
            finally:
                await session.close()

    fastapi_app.dependency_overrides[get_db_session] = override_get_db

    transport = ASGITransport(app=fastapi_app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c

    fastapi_app.dependency_overrides.clear()


@pytest.fixture
def mock_s3(monkeypatch: pytest.MonkeyPatch) -> dict[str, AsyncMock]:
    upload_url_mock = AsyncMock(return_value="https://s3.example.com/presigned-put")
    download_url_mock = AsyncMock(return_value="https://s3.example.com/presigned-get")
    delete_mock = AsyncMock(return_value=None)
    delete_many_mock = AsyncMock(return_value=[])

    monkeypatch.setattr(storage_ops, "generate_upload_url", upload_url_mock)
    monkeypatch.setattr(storage_ops, "generate_download_url", download_url_mock)
    monkeypatch.setattr(storage_ops, "delete", delete_mock)
    monkeypatch.setattr(storage_ops, "delete_many", delete_many_mock)

    return {
        "generate_upload_url": upload_url_mock,
        "generate_download_url": download_url_mock,
        "delete": delete_mock,
        "delete_many": delete_many_mock,
    }


@pytest.fixture
def auth_headers() -> dict[str, str]:
    return {"Authorization": "Bearer mock-token-clerk_user_1"}


@pytest.fixture
def other_auth_headers() -> dict[str, str]:
    return {"Authorization": "Bearer mock-token-clerk_user_2"}
