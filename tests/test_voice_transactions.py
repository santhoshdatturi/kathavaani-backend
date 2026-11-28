from decimal import Decimal
from unittest.mock import patch

import pytest
from httpx import AsyncClient

from src.core.config import settings
from src.models.transaction import TransactionType
from src.models.voice import (
    VoiceAction,
    VoiceCustomerExtraction,
    VoiceExtraction,
    VoiceTransactionData,
)


async def test_voice_requires_authentication(client: AsyncClient) -> None:
    resp = await client.post(
        "/v1/voice/00000000-0000-0000-0000-000000000001",
        files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
    )
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "authentication_required"

    home_resp = await client.post(
        "/v1/voice",
        files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
    )
    assert home_resp.status_code == 401


async def test_unconfigured_gemini_returns_503_and_logs(
    client: AsyncClient,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    customer = (
        await client.post(
            "/v1/customers",
            headers=auth_headers,
            json={"name": "Ramesh Kumar"},
        )
    ).json()

    monkeypatch.setattr(settings, "GEMINI_API_KEY", "")
    resp = await client.post(
        f"/v1/voice/{customer['id']}",
        headers=auth_headers,
        files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
    )
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "dependency_unavailable"
    assert "GEMINI_API_KEY" in caplog.text


async def test_customer_voice_extracts_structured_output(
    client: AsyncClient,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    customer = (
        await client.post(
            "/v1/customers",
            headers=auth_headers,
            json={"name": "Ramesh Kumar"},
        )
    ).json()

    monkeypatch.setattr(settings, "GEMINI_API_KEY", "test-gemini-key")
    expected = VoiceCustomerExtraction(
        action=VoiceAction.TRANSACTION,
        transaction=VoiceTransactionData(
            type=TransactionType.CREDIT_GIVEN,
            amount=Decimal("200.00"),
        ),
    )

    with patch(
        "src.services.voice_service._generate_structured_sync",
        return_value=expected,
    ) as mock_extract:
        resp = await client.post(
            f"/v1/voice/{customer['id']}",
            headers=auth_headers,
            files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
        )

    assert resp.status_code == 200
    assert resp.json() == {
        "action": "transaction",
        "transaction": {"type": "credit_given", "amount": "200.00"},
    }
    mock_extract.assert_called_once()


async def test_voice_resolves_customer_and_handles_ambiguity(
    client: AsyncClient,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    c1 = (
        await client.post(
            "/v1/customers",
            headers=auth_headers,
            json={"name": "Ramesh Kumar"},
        )
    ).json()
    c2 = (
        await client.post(
            "/v1/customers",
            headers=auth_headers,
            json={"name": "Ramesh Reddy", "aliases": ["Temple Ramesh"]},
        )
    ).json()

    monkeypatch.setattr(settings, "GEMINI_API_KEY", "test-gemini-key")

    # 1. Exact alias resolves uniquely
    with patch(
        "src.services.voice_service._generate_structured_sync",
        return_value=VoiceExtraction(
            action=VoiceAction.TRANSACTION,
            customer_query="Temple Ramesh",
            transaction=VoiceTransactionData(
                type=TransactionType.PAYMENT_RECEIVED,
                amount=Decimal("100.00"),
            ),
        ),
    ):
        matched_resp = await client.post(
            "/v1/voice",
            headers=auth_headers,
            files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
        )
    assert matched_resp.status_code == 200
    matched_data = matched_resp.json()
    assert matched_data["action"] == "transaction"
    assert matched_data["transaction"] == {
        "type": "payment_received",
        "amount": "100.00",
    }
    assert matched_data["resolution"]["status"] == "matched"
    assert matched_data["resolution"]["customer"]["id"] == c2["id"]

    # 2. Ambiguous name returns candidates
    with patch(
        "src.services.voice_service._generate_structured_sync",
        return_value=VoiceExtraction(
            action=VoiceAction.TRANSACTION,
            customer_query="Ramesh",
            transaction=VoiceTransactionData(
                type=TransactionType.CREDIT_GIVEN,
                amount=Decimal("200.00"),
            ),
        ),
    ):
        ambig_resp = await client.post(
            "/v1/voice",
            headers=auth_headers,
            files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
        )
    assert ambig_resp.status_code == 200
    ambig_data = ambig_resp.json()
    assert ambig_data["resolution"]["status"] == "ambiguous"
    candidate_ids = {c["id"] for c in ambig_data["resolution"]["candidates"]}
    assert candidate_ids == {c1["id"], c2["id"]}
