from decimal import Decimal
from unittest.mock import patch

import pytest
from httpx import AsyncClient

from src.core.config import settings
from src.models.transaction import CustomerTransactionType, SupplierTransactionType
from src.models.voice import (
    VoiceAction,
    VoiceCandidateSelection,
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
        "error_message": None,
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
        "error_message": None,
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
            party_variants=["Temple Ramesh"],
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
    assert matched_data["party_query"] == "Temple Ramesh"
    assert "party_variants" not in matched_data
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
            party_variants=["Ramesh"],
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
            party_variants=["rice supplier"],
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
    assert sup_data["party_query"] == "rice supplier"
    assert sup_data["supplier_transaction"] == {
        "type": "credit_received",
        "amount": "2000.00",
    }
    assert sup_data["supplier_resolution"]["status"] == "matched"
    assert sup_data["supplier_resolution"]["supplier"]["id"] == s1["id"]
    assert sup_data["customer_resolution"] is None


async def test_voice_pattern_a_variants_and_ai_candidate_selection(
    client: AsyncClient,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sub1 = (
        await client.post(
            "/v1/suppliers",
            headers=auth_headers,
            json={"name": "Subbayya Ltd"},
        )
    ).json()
    sub2 = (
        await client.post(
            "/v1/suppliers",
            headers=auth_headers,
            json={"name": "Subbayya Stores"},
        )
    ).json()
    await client.post(
        "/v1/suppliers",
        headers=auth_headers,
        json={"name": "Kiran Hardware"},
    )

    monkeypatch.setattr(settings, "GEMINI_API_KEY", "test-gemini-key")

    # 1. Pattern A variants hit >= 85% directly without invoking Stage 2 selector
    with (
        patch(
            "src.services.voice_service._generate_structured_sync",
            return_value=VoiceExtraction(
                action=VoiceAction.SUPPLIER_TRANSACTION,
                party_variants=["Subbaiah Limited", "Subbayya Ltd", "Subbaiah Ltd"],
                supplier_transaction=VoiceSupplierTransactionData(
                    type=SupplierTransactionType.CREDIT_RECEIVED,
                    amount=Decimal("4000.00"),
                ),
            ),
        ),
        patch(
            "src.services.voice_service._select_party_candidates_sync",
        ) as mock_selector,
    ):
        resp_variant = await client.post(
            "/v1/voice",
            headers=auth_headers,
            files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
        )
    assert resp_variant.status_code == 200
    assert mock_selector.call_count == 0
    assert resp_variant.json()["party_query"] == "Subbaiah Limited"
    assert resp_variant.json()["supplier_resolution"]["status"] == "matched"
    assert resp_variant.json()["supplier_resolution"]["supplier"]["id"] == sub1["id"]

    # 2. Best score < 85% without matching variant sends candidates to Gemini: picks 1 -> matched
    with (
        patch(
            "src.services.voice_service._generate_structured_sync",
            return_value=VoiceExtraction(
                action=VoiceAction.SUPPLIER_TRANSACTION,
                party_variants=["Subbaiah Limited"],
                supplier_transaction=VoiceSupplierTransactionData(
                    type=SupplierTransactionType.CREDIT_RECEIVED,
                    amount=Decimal("4000.00"),
                ),
            ),
        ),
        patch(
            "src.services.voice_service._select_party_candidates_sync",
            return_value=VoiceCandidateSelection(selected_ids=["1"]),
        ) as mock_selector,
    ):
        resp_ai_one = await client.post(
            "/v1/voice",
            headers=auth_headers,
            files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
        )
    assert resp_ai_one.status_code == 200
    assert mock_selector.call_count == 1
    assert resp_ai_one.json()["supplier_resolution"]["status"] == "matched"
    assert resp_ai_one.json()["supplier_resolution"]["matched_by"] == "ai"
    assert resp_ai_one.json()["supplier_resolution"]["supplier"]["id"] == sub1["id"]

    # 3. < 85% where Gemini picks multiple IDs -> ambiguous with those candidates
    with (
        patch(
            "src.services.voice_service._generate_structured_sync",
            return_value=VoiceExtraction(
                action=VoiceAction.SUPPLIER_TRANSACTION,
                party_variants=["Subbaiah Limited"],
                supplier_transaction=VoiceSupplierTransactionData(
                    type=SupplierTransactionType.CREDIT_RECEIVED,
                    amount=Decimal("4000.00"),
                ),
            ),
        ),
        patch(
            "src.services.voice_service._select_party_candidates_sync",
            return_value=VoiceCandidateSelection(selected_ids=["1", "2"]),
        ),
    ):
        resp_ai_multi = await client.post(
            "/v1/voice",
            headers=auth_headers,
            files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
        )
    assert resp_ai_multi.status_code == 200
    res_multi = resp_ai_multi.json()["supplier_resolution"]
    assert res_multi["status"] == "ambiguous"
    assert res_multi["matched_by"] == "ai"
    assert [c["id"] for c in res_multi["candidates"]] == [sub1["id"], sub2["id"]]

    # 4. < 85% where Gemini picks none -> not_found
    with (
        patch(
            "src.services.voice_service._generate_structured_sync",
            return_value=VoiceExtraction(
                action=VoiceAction.SUPPLIER_TRANSACTION,
                party_variants=["Subbaiah Limited"],
                supplier_transaction=VoiceSupplierTransactionData(
                    type=SupplierTransactionType.CREDIT_RECEIVED,
                    amount=Decimal("4000.00"),
                ),
            ),
        ),
        patch(
            "src.services.voice_service._select_party_candidates_sync",
            return_value=VoiceCandidateSelection(selected_ids=[]),
        ),
    ):
        resp_ai_none = await client.post(
            "/v1/voice",
            headers=auth_headers,
            files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
        )
    assert resp_ai_none.status_code == 200
    assert resp_ai_none.json()["supplier_resolution"]["status"] == "not_found"

    # 5. Multiple >= 85% hits bypass Gemini and return only the >= 85% candidates (even if < 5)
    with (
        patch(
            "src.services.voice_service._generate_structured_sync",
            return_value=VoiceExtraction(
                action=VoiceAction.SUPPLIER_TRANSACTION,
                party_variants=["Subbayya"],
                supplier_transaction=VoiceSupplierTransactionData(
                    type=SupplierTransactionType.PAYMENT_MADE,
                    amount=Decimal("500.00"),
                ),
            ),
        ),
        patch(
            "src.services.voice_service._select_party_candidates_sync",
        ) as mock_selector,
    ):
        resp_strong_multi = await client.post(
            "/v1/voice",
            headers=auth_headers,
            files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
        )
    assert resp_strong_multi.status_code == 200
    assert mock_selector.call_count == 0
    strong_res = resp_strong_multi.json()["supplier_resolution"]
    assert strong_res["status"] == "ambiguous"
    assert {c["id"] for c in strong_res["candidates"]} == {sub1["id"], sub2["id"]}

    # 6. Unknown / unintelligible voice defaults to unknown with clear error_message
    assert VoiceExtraction().action == VoiceAction.UNKNOWN
    with patch(
        "src.services.voice_service._generate_structured_sync",
        return_value=VoiceExtraction(
            action=VoiceAction.UNKNOWN,
            party_variants=["Something"],
            error_message="Please clearly say customer or supplier, name, and amount.",
        ),
    ):
        unknown_resp = await client.post(
            "/v1/voice",
            headers=auth_headers,
            files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
        )
    assert unknown_resp.status_code == 200
    unknown_data = unknown_resp.json()
    assert unknown_data["action"] == "unknown"
    assert unknown_data["party_query"] is None
    assert unknown_data["customer_resolution"] is None
    assert unknown_data["supplier_resolution"] is None
    assert (
        unknown_data["error_message"]
        == "Please clearly say customer or supplier, name, and amount."
    )
