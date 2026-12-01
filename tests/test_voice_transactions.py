import asyncio
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import AsyncClient

from src.core.config import settings
from src.models.transaction import CustomerTransactionType, SupplierTransactionType
from src.models.voice import (
    ReminderAmountMode,
    ReminderTone,
    VoiceAction,
    VoiceBatchExtractionItem,
    VoiceCandidateSelection,
    VoiceCustomerExtraction,
    VoiceCustomerTransactionData,
    VoiceExtraction,
    VoicePartyDetails,
    VoicePartyExtraction,
    VoiceReminderFilter,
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

    party_resp = await client.post(
        "/v1/voice/party",
        files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
    )
    assert party_resp.status_code == 401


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
        "src.services.voice_service._generate_structured",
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
        "reminder_filter": None,
        "reminder": None,
        "error_message": None,
    }

    with patch(
        "src.services.voice_service._generate_structured",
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
        "src.services.voice_service._generate_structured",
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
        "src.services.voice_service._generate_structured",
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
        "src.services.voice_service._generate_structured",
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
            "src.services.voice_service._generate_structured",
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
            "src.services.voice_service._select_party_candidates",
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
            "src.services.voice_service._generate_structured",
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
            "src.services.voice_service._select_party_candidates",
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
            "src.services.voice_service._generate_structured",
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
            "src.services.voice_service._select_party_candidates",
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
            "src.services.voice_service._generate_structured",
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
            "src.services.voice_service._select_party_candidates",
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
            "src.services.voice_service._generate_structured",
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
            "src.services.voice_service._select_party_candidates",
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
        "src.services.voice_service._generate_structured",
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


async def test_voice_party_creation_and_form_fill(
    client: AsyncClient,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "test-gemini-key")

    # 1. Home voice "create_supplier" extracts cleaned party_details with no DB resolution
    with patch(
        "src.services.voice_service._generate_structured",
        return_value=VoiceExtraction(
            action=VoiceAction.CREATE_SUPPLIER,
            party_details=VoicePartyDetails(
                name="  Subbayya   Ltd ",
                phone=" 239-085-7023 ",
                aliases_text="Rice Mill, rice mill, Main Road",
            ),
        ),
    ):
        sup_create_resp = await client.post(
            "/v1/voice",
            headers=auth_headers,
            files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
        )
    assert sup_create_resp.status_code == 200
    sup_data = sup_create_resp.json()
    assert sup_data["action"] == "create_supplier"
    assert sup_data["customer_resolution"] is None
    assert sup_data["supplier_resolution"] is None
    assert sup_data["party_details"] == {
        "name": "Subbayya Ltd",
        "phone": "2390857023",
        "clear_phone": False,
        "aliases_text": "Rice Mill, Main Road",
    }

    # 2. Form voice endpoint /v1/voice/party extracts details directly for open modal
    with patch(
        "src.services.voice_service._generate_structured",
        return_value=VoicePartyExtraction(
            action=VoiceAction.CREATE_PARTY,
            party_details=VoicePartyDetails(
                name="Ramesh Kumar",
                phone="98765 43210",
                aliases_text="Temple Ramesh",
            ),
        ),
    ):
        form_resp = await client.post(
            "/v1/voice/party?party_kind=customer",
            headers=auth_headers,
            files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
        )
    assert form_resp.status_code == 200
    assert form_resp.json() == {
        "action": "create_party",
        "party_details": {
            "name": "Ramesh Kumar",
            "phone": "9876543210",
            "clear_phone": False,
            "aliases_text": "Temple Ramesh",
        },
        "error_message": None,
    }

    # 3. Changing name alone leaves aliases_text untouched (null), and passes current state in prompt
    with patch(
        "src.services.voice_service._generate_structured",
        return_value=VoicePartyExtraction(
            action=VoiceAction.CREATE_PARTY,
            party_details=VoicePartyDetails(
                name="Subbayya Wholesale",
                phone=None,
                aliases_text=None,
            ),
        ),
    ) as mock_gen:
        edit_resp = await client.post(
            "/v1/voice/party?party_kind=supplier",
            headers=auth_headers,
            files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
            data={
                "current_name": "Subbayya Ltd",
                "current_phone": "8765439872",
                "current_aliases": '["Kadapa highway"]',
            },
        )
    assert edit_resp.status_code == 200
    prompt_sent = mock_gen.call_args.kwargs["prompt"]
    assert "Subbayya Ltd" in prompt_sent
    assert "Kadapa highway" in prompt_sent
    assert edit_resp.json()["party_details"] == {
        "name": "Subbayya Wholesale",
        "phone": None,
        "clear_phone": False,
        "aliases_text": None,
    }

    # 4. When Gemini echoes unchanged existing values, endpoint returns unknown (no fake success)
    with patch(
        "src.services.voice_service._generate_structured",
        return_value=VoicePartyExtraction(
            action=VoiceAction.CREATE_PARTY,
            party_details=VoicePartyDetails(
                name="Subbayya Ltd",
                phone="8765439872",
                aliases_text="Kadapa highway",
            ),
        ),
    ):
        noop_resp = await client.post(
            "/v1/voice/party?party_kind=supplier",
            headers=auth_headers,
            files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
            data={
                "current_name": "Subbayya Ltd",
                "current_phone": "8765439872",
                "current_aliases": '["Kadapa highway"]',
            },
        )
    assert noop_resp.status_code == 200
    assert noop_resp.json()["action"] == "unknown"
    assert noop_resp.json()["party_details"] is None


async def test_voice_search_across_customers_and_suppliers(
    client: AsyncClient,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cust = (
        await client.post(
            "/v1/customers",
            headers=auth_headers,
            json={"name": "Lakshmi Traders"},
        )
    ).json()
    sup = (
        await client.post(
            "/v1/suppliers",
            headers=auth_headers,
            json={"name": "Lakshmi Rice Mill"},
        )
    ).json()
    only_sup = (
        await client.post(
            "/v1/suppliers",
            headers=auth_headers,
            json={"name": "Subbayya Ltd"},
        )
    ).json()

    monkeypatch.setattr(settings, "GEMINI_API_KEY", "test-gemini-key")

    # 1. search_party with a unique match across both tables returns matched on the matching entity only
    with patch(
        "src.services.voice_service._generate_structured",
        return_value=VoiceExtraction(
            action=VoiceAction.SEARCH_PARTY,
            party_variants=["Subbayya Ltd"],
        ),
    ):
        single_resp = await client.post(
            "/v1/voice",
            headers=auth_headers,
            files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
        )
    assert single_resp.status_code == 200
    single_data = single_resp.json()
    assert single_data["action"] == "search_party"
    assert single_data["customer_resolution"]["status"] == "not_found"
    assert single_data["supplier_resolution"]["status"] == "matched"
    assert single_data["supplier_resolution"]["supplier"]["id"] == only_sup["id"]

    # 2. search_party matching both a customer and a supplier returns ambiguous candidates in both
    with patch(
        "src.services.voice_service._generate_structured",
        return_value=VoiceExtraction(
            action=VoiceAction.SEARCH_PARTY,
            party_variants=["Lakshmi"],
        ),
    ):
        mixed_resp = await client.post(
            "/v1/voice",
            headers=auth_headers,
            files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
        )
    assert mixed_resp.status_code == 200
    mixed_data = mixed_resp.json()
    assert mixed_data["customer_resolution"]["status"] == "ambiguous"
    assert [c["id"] for c in mixed_data["customer_resolution"]["candidates"]] == [
        cust["id"]
    ]
    assert mixed_data["supplier_resolution"]["status"] == "ambiguous"
    assert [s["id"] for s in mixed_data["supplier_resolution"]["candidates"]] == [
        sup["id"]
    ]

    # 3. search_customer scopes results strictly to customers
    with patch(
        "src.services.voice_service._generate_structured",
        return_value=VoiceExtraction(
            action=VoiceAction.SEARCH_CUSTOMER,
            party_variants=["Lakshmi"],
        ),
    ):
        cust_only_resp = await client.post(
            "/v1/voice",
            headers=auth_headers,
            files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
        )
    assert cust_only_resp.status_code == 200
    cust_only_data = cust_only_resp.json()
    assert cust_only_data["customer_resolution"]["status"] == "matched"
    assert cust_only_data["customer_resolution"]["customer"]["id"] == cust["id"]
    assert cust_only_data["supplier_resolution"] is None


async def test_voice_batch_extracts_and_resolves_multiple_entries(
    client: AsyncClient,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ramesh1 = (
        await client.post(
            "/v1/customers",
            headers=auth_headers,
            json={"name": "Ramesh Anna", "aliases": ["Temple Ramesh"]},
        )
    ).json()
    ramesh2 = (
        await client.post(
            "/v1/customers",
            headers=auth_headers,
            json={"name": "Ramesh Dairy"},
        )
    ).json()
    suresh = (
        await client.post(
            "/v1/customers",
            headers=auth_headers,
            json={"name": "Suresh Kumar"},
        )
    ).json()
    subbayya = (
        await client.post(
            "/v1/suppliers",
            headers=auth_headers,
            json={"name": "Subbayya Suppliers"},
        )
    ).json()

    monkeypatch.setattr(settings, "GEMINI_API_KEY", "test-gemini-key")

    # 1. Customer batch resolves matched, ambiguous, and create_customer while enforcing single party kind (drops stray supplier item)
    with patch(
        "src.services.voice_service._generate_structured",
        return_value=VoiceExtraction(
            action=VoiceAction.BATCH,
            batch_items=[
                VoiceBatchExtractionItem(
                    action=VoiceAction.CUSTOMER_TRANSACTION,
                    party_variants=["Temple Ramesh"],
                    customer_transaction=VoiceCustomerTransactionData(
                        type=CustomerTransactionType.CREDIT_GIVEN,
                        amount=Decimal("450.00"),
                    ),
                ),
                VoiceBatchExtractionItem(
                    action=VoiceAction.CUSTOMER_TRANSACTION,
                    party_variants=["Ramesh"],
                    customer_transaction=VoiceCustomerTransactionData(
                        type=CustomerTransactionType.PAYMENT_RECEIVED,
                        amount=Decimal("300.00"),
                    ),
                ),
                VoiceBatchExtractionItem(
                    action=VoiceAction.SUPPLIER_TRANSACTION,
                    party_variants=["Subbayya Suppliers"],
                    supplier_transaction=VoiceSupplierTransactionData(
                        type=SupplierTransactionType.PAYMENT_MADE,
                        amount=Decimal("2500.00"),
                    ),
                ),
                VoiceBatchExtractionItem(
                    action=VoiceAction.CUSTOMER_TRANSACTION,
                    party_variants=["Suresh Kumar"],
                    customer_transaction=VoiceCustomerTransactionData(
                        type=CustomerTransactionType.PAYMENT_RECEIVED,
                        amount=Decimal("1000.00"),
                    ),
                ),
            ],
        ),
    ):
        batch_resp = await client.post(
            "/v1/voice",
            headers=auth_headers,
            files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
        )
    assert batch_resp.status_code == 200
    batch_data = batch_resp.json()
    assert batch_data["action"] == "batch"
    items = batch_data["batch_items"]
    assert len(items) == 3

    assert items[0]["action"] == "customer_transaction"
    assert items[0]["customer_resolution"]["status"] == "matched"
    assert items[0]["customer_resolution"]["customer"]["id"] == ramesh1["id"]
    assert "note" not in items[0]

    assert items[1]["action"] == "customer_transaction"
    assert items[1]["customer_resolution"]["status"] == "ambiguous"
    assert {c["id"] for c in items[1]["customer_resolution"]["candidates"]} == {
        ramesh1["id"],
        ramesh2["id"],
    }

    assert items[2]["action"] == "customer_transaction"
    assert items[2]["customer_resolution"]["status"] == "matched"
    assert items[2]["customer_resolution"]["customer"]["id"] == suresh["id"]

    # 1b. Supplier-only batch resolves only suppliers
    with patch(
        "src.services.voice_service._generate_structured",
        return_value=VoiceExtraction(
            action=VoiceAction.BATCH,
            batch_items=[
                VoiceBatchExtractionItem(
                    action=VoiceAction.SUPPLIER_TRANSACTION,
                    party_variants=["Subbayya Suppliers"],
                    supplier_transaction=VoiceSupplierTransactionData(
                        type=SupplierTransactionType.PAYMENT_MADE,
                        amount=Decimal("2500.00"),
                    ),
                ),
                VoiceBatchExtractionItem(
                    action=VoiceAction.SUPPLIER_TRANSACTION,
                    party_variants=["Unknown Supplier"],
                    supplier_transaction=VoiceSupplierTransactionData(
                        type=SupplierTransactionType.CREDIT_RECEIVED,
                        amount=Decimal("1200.00"),
                    ),
                ),
            ],
        ),
    ):
        sup_batch_resp = await client.post(
            "/v1/voice",
            headers=auth_headers,
            files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
        )
    assert sup_batch_resp.status_code == 200
    sup_items = sup_batch_resp.json()["batch_items"]
    assert len(sup_items) == 2
    assert sup_items[0]["action"] == "supplier_transaction"
    assert sup_items[0]["supplier_resolution"]["supplier"]["id"] == subbayya["id"]
    assert sup_items[0]["customer_resolution"] is None
    assert sup_items[1]["supplier_resolution"]["status"] == "not_found"

    # 2. Single-item batch unwraps into normal single-command response
    with patch(
        "src.services.voice_service._generate_structured",
        return_value=VoiceExtraction(
            action=VoiceAction.BATCH,
            batch_items=[
                VoiceBatchExtractionItem(
                    action=VoiceAction.CUSTOMER_TRANSACTION,
                    party_variants=["Suresh Kumar"],
                    customer_transaction=VoiceCustomerTransactionData(
                        type=CustomerTransactionType.PAYMENT_RECEIVED,
                        amount=Decimal("250.00"),
                    ),
                ),
            ],
        ),
    ):
        single_unwrap = await client.post(
            "/v1/voice",
            headers=auth_headers,
            files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
        )
    assert single_unwrap.status_code == 200
    unwrap_data = single_unwrap.json()
    assert unwrap_data["action"] == "customer_transaction"
    assert unwrap_data["batch_items"] == []
    assert unwrap_data["customer_resolution"]["status"] == "matched"
    assert unwrap_data["customer_resolution"]["customer"]["id"] == suresh["id"]

    # 3. Empty batch degrades safely to unknown
    with patch(
        "src.services.voice_service._generate_structured",
        return_value=VoiceExtraction(
            action=VoiceAction.BATCH,
            batch_items=[],
        ),
    ):
        empty_batch = await client.post(
            "/v1/voice",
            headers=auth_headers,
            files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
        )
    assert empty_batch.status_code == 200
    assert empty_batch.json()["action"] == "unknown"


async def test_voice_and_rest_payment_reminders(
    client: AsyncClient,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await client.patch(
        "/v1/me/preferences",
        headers=auth_headers,
        json={
            "preferred_language": "en",
            "shop_name": "Sri Sai Kirana",
            "upi_id": "srisai@okicici",
        },
    )

    c_high = (
        await client.post(
            "/v1/customers",
            headers=auth_headers,
            json={"name": "Ramesh Kumar", "phone": "9876543210"},
        )
    ).json()
    c_mid = (
        await client.post(
            "/v1/customers",
            headers=auth_headers,
            json={"name": "Suresh Reddy", "phone": "9123456780"},
        )
    ).json()
    c_zero = (
        await client.post(
            "/v1/customers",
            headers=auth_headers,
            json={"name": "Zero Due Customer"},
        )
    ).json()

    await client.post(
        "/v1/transactions/customer",
        headers=auth_headers,
        json={
            "customer_id": c_high["id"],
            "type": "credit_given",
            "amount": "2400.00",
            "idempotency_key": "rem-tx-1",
        },
    )
    await client.post(
        "/v1/transactions/customer",
        headers=auth_headers,
        json={
            "customer_id": c_mid["id"],
            "type": "credit_given",
            "amount": "800.00",
            "idempotency_key": "rem-tx-2",
        },
    )

    monkeypatch.setattr(settings, "GEMINI_API_KEY", "test-gemini-key")

    # 1. Named customer payment request drafts localized message with shop_name and upi_id
    with (
        patch(
            "src.services.voice_service._generate_structured",
            return_value=VoiceExtraction(
                action=VoiceAction.PAYMENT_REQUEST,
                party_variants=["Ramesh Kumar"],
                reminder_filter=VoiceReminderFilter(tone=ReminderTone.POLITE),
            ),
        ),
        patch(
            "src.services.reminder_service._generate_drafts",
            side_effect=RuntimeError("skip live llm"),
        ),
    ):
        named_resp = await client.post(
            "/v1/voice",
            headers=auth_headers,
            files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
        )
    assert named_resp.status_code == 200
    named_data = named_resp.json()
    assert named_data["action"] == "payment_request"
    assert named_data["customer_resolution"]["status"] == "matched"
    rem = named_data["reminder"]
    assert rem["mode"] == "single"
    assert rem["shop_name"] == "Sri Sai Kirana"
    assert rem["upi_id"] == "srisai@okicici"
    assert len(rem["entries"]) == 1
    assert rem["entries"][0]["customer"]["id"] == c_high["id"]
    assert rem["amount_mode"] == "open"
    assert rem["entries"][0]["requested_amount"] is None
    assert "2,400" in rem["entries"][0]["message"]
    assert "Sri Sai Kirana" in rem["entries"][0]["message"]

    # 1b. Specified/promised amount puts exact requested_amount for QR
    with (
        patch(
            "src.services.voice_service._generate_structured",
            return_value=VoiceExtraction(
                action=VoiceAction.PAYMENT_REQUEST,
                party_variants=["Ramesh Kumar"],
                reminder_filter=VoiceReminderFilter(
                    amount_mode=ReminderAmountMode.SPECIFIED,
                    requested_amount=Decimal("500"),
                ),
            ),
        ),
        patch(
            "src.services.reminder_service._generate_drafts",
            side_effect=RuntimeError("skip live llm"),
        ),
    ):
        partial_resp = await client.post(
            "/v1/voice",
            headers=auth_headers,
            files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
        )
    assert partial_resp.status_code == 200
    partial_rem = partial_resp.json()["reminder"]
    assert partial_rem["amount_mode"] == "specified"
    assert partial_rem["entries"][0]["requested_amount"] == "500.00"
    assert "500" in partial_rem["entries"][0]["message"]

    # 1c. Explicit full payment request via customer-scoped endpoint /v1/voice/customers/{id}
    with (
        patch(
            "src.services.voice_service._generate_structured",
            return_value=VoiceCustomerExtraction(
                action=VoiceAction.PAYMENT_REQUEST,
                reminder_filter=VoiceReminderFilter(
                    amount_mode=ReminderAmountMode.FULL
                ),
            ),
        ),
        patch(
            "src.services.reminder_service._generate_drafts",
            side_effect=RuntimeError("skip live llm"),
        ),
    ):
        cust_voice_rem = await client.post(
            f"/v1/voice/customers/{c_high['id']}",
            headers=auth_headers,
            files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
        )
    assert cust_voice_rem.status_code == 200
    cust_rem_data = cust_voice_rem.json()
    assert cust_rem_data["action"] == "payment_request"
    assert cust_rem_data["reminder"]["amount_mode"] == "full"
    assert cust_rem_data["reminder"]["entries"][0]["requested_amount"] == "2400.00"

    # 2. Named customer with zero balance resolves customer but emits no due entries
    with patch(
        "src.services.voice_service._generate_structured",
        return_value=VoiceExtraction(
            action=VoiceAction.PAYMENT_REQUEST,
            party_variants=["Zero Due Customer"],
        ),
    ):
        zero_resp = await client.post(
            "/v1/voice",
            headers=auth_headers,
            files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
        )
    assert zero_resp.status_code == 200
    zero_data = zero_resp.json()
    assert zero_data["customer_resolution"]["customer"]["id"] == c_zero["id"]
    assert zero_data["reminder"]["entries"] == []

    # 3. Filtered payment request ("above 1000") fetches matching positive-due customers sorted highest first
    with (
        patch(
            "src.services.voice_service._generate_structured",
            return_value=VoiceExtraction(
                action=VoiceAction.PAYMENT_REQUEST,
                party_variants=[],
                reminder_filter=VoiceReminderFilter(
                    min_amount=Decimal("1000"),
                    top_n=5,
                    tone=ReminderTone.FIRM,
                ),
            ),
        ),
        patch(
            "src.services.reminder_service._generate_drafts",
            side_effect=RuntimeError("skip live llm"),
        ),
    ):
        filtered_resp = await client.post(
            "/v1/voice",
            headers=auth_headers,
            files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
        )
    assert filtered_resp.status_code == 200
    filt_rem = filtered_resp.json()["reminder"]
    assert filt_rem["mode"] == "filtered"
    assert [e["customer"]["id"] for e in filt_rem["entries"]] == [c_high["id"]]

    # 4. REST POST /v1/reminders/draft supports tone & language override
    with patch(
        "src.services.reminder_service._generate_drafts",
        side_effect=RuntimeError("skip live llm"),
    ):
        draft_resp = await client.post(
            "/v1/reminders/draft",
            headers=auth_headers,
            json={
                "customer_ids": [c_mid["id"]],
                "tone": "firm",
                "language": "te",
            },
        )
    assert draft_resp.status_code == 200
    draft_data = draft_resp.json()
    assert len(draft_data["entries"]) == 1
    assert "800" in draft_data["entries"][0]["message"]
    assert "srisai@okicici" in draft_data["entries"][0]["message"]


async def test_gemini_provider_timeout_and_lifecycle(
    client: AsyncClient,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.infrastructure.providers import gemini as gemini_provider

    monkeypatch.setattr(settings, "GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setattr(settings, "GEMINI_TIMEOUT_SECONDS", 0.05)

    async def _stalled_generate_content(**_kwargs: object) -> object:
        await asyncio.sleep(5)
        return MagicMock(text="{}")

    fake_client = MagicMock()
    fake_client.aio.models.generate_content = _stalled_generate_content
    fake_client.aio.aclose = AsyncMock()
    fake_client.close = MagicMock()

    with patch.object(gemini_provider, "_build_client", return_value=fake_client):
        await gemini_provider.init_gemini_client()
        try:
            resp = await client.post(
                "/v1/voice",
                headers=auth_headers,
                files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
            )
        finally:
            await gemini_provider.close_gemini_client()

    assert resp.status_code == 502
    assert resp.json()["error"]["code"] == "external_service_failed"
    assert fake_client.aio.aclose.await_count == 1
    assert fake_client.close.call_count == 1


async def test_voice_resolves_multiple_candidates_sharing_name_token(
    client: AsyncClient,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    c1 = (
        await client.post(
            "/v1/customers",
            headers=auth_headers,
            json={"name": "Venkatesh Raj"},
        )
    ).json()
    c2 = (
        await client.post(
            "/v1/customers",
            headers=auth_headers,
            json={"name": "Venkatesh Babu"},
        )
    ).json()

    monkeypatch.setattr(settings, "GEMINI_API_KEY", "test-gemini-key")

    with patch(
        "src.services.voice_service._generate_structured",
        return_value=VoiceExtraction(
            action=VoiceAction.SEARCH_PARTY,
            party_variants=["Venkatesh", "Venkat"],
        ),
    ):
        resp = await client.post(
            "/v1/voice",
            headers=auth_headers,
            files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
        )
    assert resp.status_code == 200
    data = resp.json()
    assert data["customer_resolution"]["status"] == "ambiguous"
    candidate_ids = {c["id"] for c in data["customer_resolution"]["candidates"]}
    assert candidate_ids == {c1["id"], c2["id"]}


async def test_voice_alias_match_does_not_hide_other_token_matches(
    client: AsyncClient,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    c1 = (
        await client.post(
            "/v1/customers",
            headers=auth_headers,
            json={"name": "Venkatesh Raja", "aliases": ["Venkat", "Venkatesh"]},
        )
    ).json()
    c2 = (
        await client.post(
            "/v1/customers",
            headers=auth_headers,
            json={"name": "Venkatesh raj", "aliases": ["Hero venkatesh"]},
        )
    ).json()

    monkeypatch.setattr(settings, "GEMINI_API_KEY", "test-gemini-key")

    with patch(
        "src.services.voice_service._generate_structured",
        return_value=VoiceExtraction(
            action=VoiceAction.CUSTOMER_TRANSACTION,
            party_variants=["Venkatesh", "Venkates", "Venkat", "Venkatesa"],
            customer_transaction=VoiceCustomerTransactionData(
                type=CustomerTransactionType.CREDIT_GIVEN,
                amount=Decimal("200"),
            ),
        ),
    ):
        resp = await client.post(
            "/v1/voice",
            headers=auth_headers,
            files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
        )
    assert resp.status_code == 200
    data = resp.json()
    assert data["customer_resolution"]["status"] == "ambiguous"
    candidate_ids = {c["id"] for c in data["customer_resolution"]["candidates"]}
    assert candidate_ids == {c1["id"], c2["id"]}
