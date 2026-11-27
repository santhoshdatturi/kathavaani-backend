from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import settings
from src.models.file import StoredFile


async def test_files_require_authentication(client: AsyncClient) -> None:
    response = await client.get("/v1/files")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "authentication_required"


async def test_auth_session_sync_creates_user(
    client: AsyncClient,
    auth_headers: dict[str, str],
) -> None:
    first = await client.post("/v1/auth/session", headers=auth_headers)
    assert first.status_code == 200
    assert first.json()["is_new_user"] is True
    assert first.json()["user"]["id"] == "clerk_user_1"

    second = await client.post("/v1/auth/session", headers=auth_headers)
    assert second.status_code == 200
    assert second.json()["is_new_user"] is False


@pytest.mark.usefixtures("mock_s3")
async def test_upload_url_list_download_and_delete(
    client: AsyncClient,
    db_session: AsyncSession,
    auth_headers: dict[str, str],
    other_auth_headers: dict[str, str],
    mock_s3: dict[str, AsyncMock],
) -> None:
    create_resp = await client.post(
        "/v1/files/upload-url",
        headers=auth_headers,
        json={"filename": "sample audio.wav", "mime_type": "audio/wav"},
    )
    assert create_resp.status_code == 201
    created = create_resp.json()
    assert created["upload_url"] == "https://s3.example.com/presigned-put"
    file_id = created["file_id"]

    # Inactive files cannot be downloaded yet
    inactive_dl = await client.get(
        f"/v1/files/{file_id}/download-url",
        headers=auth_headers,
    )
    assert inactive_dl.status_code == 404

    # Activate file in DB
    stored = await db_session.get(StoredFile, UUID(file_id))
    assert stored is not None
    stored.is_active = True
    await db_session.commit()

    # Owner can list and get download URL
    list_resp = await client.get("/v1/files", headers=auth_headers)
    assert list_resp.status_code == 200
    assert len(list_resp.json()) == 1
    assert list_resp.json()[0]["filename"] == "sample audio.wav"

    dl_resp = await client.get(
        f"/v1/files/{file_id}/download-url",
        headers=auth_headers,
    )
    assert dl_resp.status_code == 200
    assert dl_resp.json()["download_url"] == "https://s3.example.com/presigned-get"

    # Other user cannot access or delete
    other_dl = await client.get(
        f"/v1/files/{file_id}/download-url",
        headers=other_auth_headers,
    )
    assert other_dl.status_code == 404

    other_del = await client.delete(
        f"/v1/files/{file_id}",
        headers=other_auth_headers,
    )
    assert other_del.status_code == 404

    # Owner can delete
    del_resp = await client.delete(f"/v1/files/{file_id}", headers=auth_headers)
    assert del_resp.status_code == 204
    mock_s3["delete"].assert_awaited_once()


async def test_unconfigured_clerk_returns_503_and_logs(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(settings, "CLERK_SECRET_KEY", "")
    monkeypatch.setattr(settings, "CLERK_JWT_KEY", "")

    response = await client.get(
        "/v1/files",
        headers={"Authorization": "Bearer real-looking-jwt-without-config"},
    )
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "authentication_service_unavailable"
    assert "CLERK_SECRET_KEY" in caplog.text


async def test_unconfigured_s3_returns_503_and_logs(
    client: AsyncClient,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(settings, "AWS_ACCESS_KEY_ID", None)
    monkeypatch.setattr(settings, "AWS_SECRET_ACCESS_KEY", None)
    monkeypatch.setattr(settings, "AWS_S3_ENDPOINT_URL", None)

    response = await client.post(
        "/v1/files/upload-url",
        headers=auth_headers,
        json={"filename": "sample.wav", "mime_type": "audio/wav"},
    )
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "storage_unavailable"
    assert "AWS_ACCESS_KEY_ID" in caplog.text
