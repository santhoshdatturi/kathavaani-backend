import pytest
from httpx import AsyncClient

from src.core.errors import DependencyUnavailable
from src.infrastructure import database


async def test_root_returns_ok(client: AsyncClient) -> None:
    response = await client.get("/")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "Kathavaani API"}


async def test_health_returns_ok(client: AsyncClient) -> None:
    response = await client.get("/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert "env" in payload


async def test_get_db_session_raises_unavailable_when_uninitialized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(database, "async_session_factory", None)
    monkeypatch.setattr(
        database, "_db_init_error", "ModuleNotFoundError: No module named 'aiosqlite'"
    )

    session_gen = database.get_db_session()
    with pytest.raises(DependencyUnavailable) as exc_info:
        await anext(session_gen)

    assert exc_info.value.safe_message == "Database service is temporarily unavailable."
