from httpx import AsyncClient


async def test_preferences_require_authentication(client: AsyncClient) -> None:
    get_resp = await client.get("/v1/me/preferences")
    assert get_resp.status_code == 401
    assert get_resp.json()["error"]["code"] == "authentication_required"

    patch_resp = await client.patch(
        "/v1/me/preferences",
        json={"preferred_language": "te"},
    )
    assert patch_resp.status_code == 401
    assert patch_resp.json()["error"]["code"] == "authentication_required"


async def test_get_default_preferences(
    client: AsyncClient,
    auth_headers: dict[str, str],
) -> None:
    response = await client.get("/v1/me/preferences", headers=auth_headers)
    assert response.status_code == 200
    assert response.json() == {
        "preferred_language": "en",
        "onboarding_completed": False,
        "voice_recording_consent": False,
    }


async def test_update_and_persist_preferences(
    client: AsyncClient,
    auth_headers: dict[str, str],
) -> None:
    update_resp = await client.patch(
        "/v1/me/preferences",
        headers=auth_headers,
        json={
            "preferred_language": "te",
            "onboarding_completed": True,
            "voice_recording_consent": True,
        },
    )
    assert update_resp.status_code == 200
    assert update_resp.json() == {
        "preferred_language": "te",
        "onboarding_completed": True,
        "voice_recording_consent": True,
    }

    # Partial update preserves other fields
    partial_resp = await client.patch(
        "/v1/me/preferences",
        headers=auth_headers,
        json={"voice_recording_consent": False},
    )
    assert partial_resp.status_code == 200
    assert partial_resp.json() == {
        "preferred_language": "te",
        "onboarding_completed": True,
        "voice_recording_consent": False,
    }

    # Subsequent GET reflects persisted state
    get_resp = await client.get("/v1/me/preferences", headers=auth_headers)
    assert get_resp.status_code == 200
    assert get_resp.json() == {
        "preferred_language": "te",
        "onboarding_completed": True,
        "voice_recording_consent": False,
    }


async def test_update_preferences_rejects_unsupported_language(
    client: AsyncClient,
    auth_headers: dict[str, str],
) -> None:
    response = await client.patch(
        "/v1/me/preferences",
        headers=auth_headers,
        json={"preferred_language": "fr"},
    )
    assert response.status_code == 422
