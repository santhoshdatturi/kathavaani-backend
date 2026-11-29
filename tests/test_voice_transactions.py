from decimal import Decimal
from unittest.mock import patch

import pytest
from httpx import AsyncClient

from src.core.config import settings
from src.models.transaction import CustomerTransactionType, SupplierTransactionType
from src.models.voice import (
    VoiceAction,
    VoiceCustomerExtraction,
    VoiceCustomerTransactionData,
    VoiceExtraction,
    VoiceSupplierExtraction,
    VoiceSupplierTransactionData,
)


async def test_voice_requires_authentication(client: AsyncClient) -> None:
    resp = await client.post(
        "/v1/voice/customers/00000000-0000-0000-0000-000000000001",
        files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
    )
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "authentication_required"

    sup_resp = await client.post(
        "/v1/voice/suppliers/00000000-0000-0000-0000-000000000001",
        files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
    )
    assert sup_resp.status_code == 401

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
        f"/v1/voice/customers/{customer['id']}",
        headers=auth_headers,
        files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
    )
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "dependency_unavailable"
    assert "GEMINI_API_KEY" in caplog.text


async def test_customer_and_supplier_voice_extract_structured_output(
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
    supplier = (
        await client.post(
            "/v1/suppliers",
            headers=auth_headers,
            json={"name": "Rice Wholesaler"},
        )
    ).json()

    monkeypatch.setattr(settings, "GEMINI_API_KEY", "test-gemini-key")

    with patch(
        "src.services.voice_service._generate_structured_sync",
        return_value=VoiceCustomerExtraction(
            action=VoiceAction.CUSTOMER_TRANSACTION,
            transaction=VoiceCustomerTransactionData(
                type=CustomerTransactionType.CREDIT_GIVEN,
                amount=Decimal("200.00"),
            ),
        ),
    ):
        c_resp = await client.post(
            f"/v1/voice/customers/{customer['id']}",
            headers=auth_headers,
            files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
        )
    assert c_resp.status_code == 200
    assert c_resp.json() == {
        "action": "customer_transaction",
        "transaction": {"type": "credit_given", "amount": "200.00"},
    }

    with patch(
        "src.services.voice_service._generate_structured_sync",
        return_value=VoiceSupplierExtraction(
            action=VoiceAction.SUPPLIER_TRANSACTION,
            transaction=VoiceSupplierTransactionData(
                type=SupplierTransactionType.CREDIT_RECEIVED,
                amount=Decimal("2000.00"),
            ),
        ),
    ):
        s_resp = await client.post(
            f"/v1/voice/suppliers/{supplier['id']}",
            headers=auth_headers,
            files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
        )
    assert s_resp.status_code == 200
    assert s_resp.json() == {
        "action": "supplier_transaction",
        "transaction": {"type": "credit_received", "amount": "2000.00"},
    }


async def test_home_voice_resolves_customer_or_supplier_and_handles_ambiguity(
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
    s1 = (
        await client.post(
            "/v1/suppliers",
            headers=auth_headers,
            json={"name": "Sri Rice Mill", "aliases": ["rice supplier"]},
        )
    ).json()

    monkeypatch.setattr(settings, "GEMINI_API_KEY", "test-gemini-key")

    # 1. Exact customer alias resolves uniquely
    with patch(
        "src.services.voice_service._generate_structured_sync",
        return_value=VoiceExtraction(
            action=VoiceAction.CUSTOMER_TRANSACTION,
            party_query="Temple Ramesh",
            customer_transaction=VoiceCustomerTransactionData(
                type=CustomerTransactionType.PAYMENT_RECEIVED,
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
    assert matched_data["action"] == "customer_transaction"
    assert matched_data["customer_transaction"] == {
        "type": "payment_received",
        "amount": "100.00",
    }
    assert matched_data["customer_resolution"]["status"] == "matched"
    assert matched_data["customer_resolution"]["customer"]["id"] == c2["id"]
    assert matched_data["supplier_resolution"] is None

    # 2. Ambiguous customer returns candidates
    with patch(
        "src.services.voice_service._generate_structured_sync",
        return_value=VoiceExtraction(
            action=VoiceAction.CUSTOMER_TRANSACTION,
            party_query="Ramesh",
            customer_transaction=VoiceCustomerTransactionData(
                type=CustomerTransactionType.CREDIT_GIVEN,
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
    assert ambig_data["customer_resolution"]["status"] == "ambiguous"
    assert {c["id"] for c in ambig_data["customer_resolution"]["candidates"]} == {
        c1["id"],
        c2["id"],
    }

    # 3. Supplier voice command resolves supplier
    with patch(
        "src.services.voice_service._generate_structured_sync",
        return_value=VoiceExtraction(
            action=VoiceAction.SUPPLIER_TRANSACTION,
            party_query="rice supplier",
            supplier_transaction=VoiceSupplierTransactionData(
                type=SupplierTransactionType.CREDIT_RECEIVED,
                amount=Decimal("2000.00"),
            ),
        ),
    ):
        sup_resp = await client.post(
            "/v1/voice",
            headers=auth_headers,
            files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
        )
    assert sup_resp.status_code == 200
    sup_data = sup_resp.json()
    assert sup_data["action"] == "supplier_transaction"
    assert sup_data["supplier_transaction"] == {
        "type": "credit_received",
        "amount": "2000.00",
    }
    assert sup_data["supplier_resolution"]["status"] == "matched"
    assert sup_data["supplier_resolution"]["supplier"]["id"] == s1["id"]
    assert sup_data["customer_resolution"] is None
