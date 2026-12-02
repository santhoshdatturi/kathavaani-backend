from uuid import UUID

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.file import StoredFile


async def test_customer_transactions_require_auth(client: AsyncClient) -> None:
    resp = await client.get("/v1/transactions/customer")
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "authentication_required"


async def test_manual_credit_payment_idempotency_and_negative_balance(
    client: AsyncClient,
    auth_headers: dict[str, str],
    other_auth_headers: dict[str, str],
) -> None:
    customer = (
        await client.post(
            "/v1/customers",
            headers=auth_headers,
            json={"name": "Ramesh Kumar"},
        )
    ).json()
    customer_id = customer["id"]

    # 1. Credit given (+200.00)
    t1 = await client.post(
        "/v1/transactions/customer",
        headers=auth_headers,
        json={
            "customer_id": customer_id,
            "type": "credit_given",
            "amount": "200.00",
            "note": "Rice and dal",
            "idempotency_key": "tx-1",
        },
    )
    assert t1.status_code == 201
    assert t1.json()["balance_after"] == "200.00"

    # 2. Idempotent retry does NOT double-charge
    t1_replay = await client.post(
        "/v1/transactions/customer",
        headers=auth_headers,
        json={
            "customer_id": customer_id,
            "type": "credit_given",
            "amount": "200.00",
            "idempotency_key": "tx-1",
        },
    )
    assert t1_replay.status_code == 200
    assert t1_replay.json()["id"] == t1.json()["id"]

    # 3. Payment received exceeding balance (-50.00 change owed to customer)
    t2 = await client.post(
        "/v1/transactions/customer",
        headers=auth_headers,
        json={
            "customer_id": customer_id,
            "type": "payment_received",
            "amount": "250.00",
            "idempotency_key": "tx-2",
        },
    )
    assert t2.status_code == 201
    assert t2.json()["balance_after"] == "-50.00"

    # Customer outstanding_balance reflects -50.00
    c_after = (
        await client.get(f"/v1/customers/{customer_id}", headers=auth_headers)
    ).json()
    assert c_after["outstanding_balance"] == "-50.00"

    # Listing scoped to owner & customer
    list_own = (
        await client.get(
            f"/v1/transactions/customer?customer_id={customer_id}", headers=auth_headers
        )
    ).json()
    assert len(list_own) == 2

    list_other = (
        await client.get("/v1/transactions/customer", headers=other_auth_headers)
    ).json()
    assert list_other == []


async def test_customer_transaction_audio_note_ownership_and_activation(
    client: AsyncClient,
    db_session: AsyncSession,
    auth_headers: dict[str, str],
    other_auth_headers: dict[str, str],
) -> None:
    customer = (
        await client.post(
            "/v1/customers",
            headers=auth_headers,
            json={"name": "Suresh"},
        )
    ).json()

    audio = StoredFile(
        filename="note.webm",
        content_type="audio/webm",
        object_key="uploads/clerk_user_1/note.webm",
        uploaded_by_id="clerk_user_1",
        is_active=False,
    )
    db_session.add(audio)
    await db_session.commit()
    await db_session.refresh(audio)

    # Other user cannot attach user 1's audio note
    other_cust = (
        await client.post(
            "/v1/customers",
            headers=other_auth_headers,
            json={"name": "Mahesh"},
        )
    ).json()
    forbidden = await client.post(
        "/v1/transactions/customer",
        headers=other_auth_headers,
        json={
            "customer_id": other_cust["id"],
            "type": "credit_given",
            "amount": "50.00",
            "audio_file_id": str(audio.id),
            "idempotency_key": "other-1",
        },
    )
    assert forbidden.status_code == 404
    assert forbidden.json()["error"]["code"] == "file_not_found"

    # Owner attaches audio note -> activates StoredFile
    ok = await client.post(
        "/v1/transactions/customer",
        headers=auth_headers,
        json={
            "customer_id": customer["id"],
            "type": "credit_given",
            "amount": "50.00",
            "audio_file_id": str(audio.id),
            "idempotency_key": "own-1",
        },
    )
    assert ok.status_code == 201
    assert UUID(ok.json()["audio_file_id"]) == audio.id
    await db_session.refresh(audio)
    assert audio.is_active is True


async def test_history_endpoint(
    client: AsyncClient,
    auth_headers: dict[str, str],
) -> None:
    c1 = (
        await client.post(
            "/v1/customers",
            headers=auth_headers,
            json={"name": "History Cust"},
        )
    ).json()
    s1 = (
        await client.post(
            "/v1/suppliers",
            headers=auth_headers,
            json={"name": "History Sup"},
        )
    ).json()

    await client.post(
        "/v1/transactions/customer",
        headers=auth_headers,
        json={
            "customer_id": c1["id"],
            "type": "credit_given",
            "amount": "300.00",
            "idempotency_key": "hist-c1",
        },
    )
    await client.post(
        "/v1/transactions/supplier",
        headers=auth_headers,
        json={
            "supplier_id": s1["id"],
            "type": "credit_received",
            "amount": "400.00",
            "idempotency_key": "hist-s1",
        },
    )

    # All history
    hist_all = (await client.get("/v1/transactions", headers=auth_headers)).json()
    assert len(hist_all) == 2
    party_kinds = {item["party_kind"] for item in hist_all}
    assert party_kinds == {"customer", "supplier"}

    # Filter by supplier
    hist_sup = (
        await client.get(
            "/v1/transactions?party_kind=supplier",
            headers=auth_headers,
        )
    ).json()
    assert len(hist_sup) == 1
    assert hist_sup[0]["party_kind"] == "supplier"

    # Filter by customer
    hist_cust = (
        await client.get(
            "/v1/transactions?party_kind=customer",
            headers=auth_headers,
        )
    ).json()
    assert len(hist_cust) == 1
    assert hist_cust[0]["party_kind"] == "customer"


async def test_customer_transactions_batch_idempotency_and_running_balance(
    client: AsyncClient,
    db_session: AsyncSession,
    auth_headers: dict[str, str],
) -> None:
    c1 = (
        await client.post(
            "/v1/customers", headers=auth_headers, json={"name": "Batch Cust 1"}
        )
    ).json()
    c2 = (
        await client.post(
            "/v1/customers", headers=auth_headers, json={"name": "Batch Cust 2"}
        )
    ).json()

    audio = StoredFile(
        filename="batch.webm",
        content_type="audio/webm",
        object_key="uploads/clerk_user_1/batch.webm",
        uploaded_by_id="clerk_user_1",
        is_active=False,
    )
    db_session.add(audio)
    await db_session.commit()
    await db_session.refresh(audio)

    batch_payload = {
        "items": [
            {
                "customer_id": c1["id"],
                "type": "credit_given",
                "amount": "150.00",
                "audio_file_id": str(audio.id),
                "idempotency_key": "batch-c-1",
            },
            {
                "customer_id": c2["id"],
                "type": "credit_given",
                "amount": "80.00",
                "audio_file_id": str(audio.id),
                "idempotency_key": "batch-c-2",
            },
            {
                "customer_id": c1["id"],
                "type": "payment_received",
                "amount": "50.00",
                "audio_file_id": str(audio.id),
                "idempotency_key": "batch-c-3",
            },
            # Duplicate idempotency_key in same batch should not double-charge
            {
                "customer_id": c1["id"],
                "type": "credit_given",
                "amount": "150.00",
                "audio_file_id": str(audio.id),
                "idempotency_key": "batch-c-1",
            },
        ]
    }

    resp = await client.post(
        "/v1/transactions/customer/batch",
        headers=auth_headers,
        json=batch_payload,
    )
    assert resp.status_code == 201
    data = resp.json()
    assert len(data) == 4
    assert data[0]["balance_after"] == "150.00"
    assert data[1]["balance_after"] == "80.00"
    assert data[2]["balance_after"] == "100.00"
    assert data[3]["id"] == data[0]["id"]

    # Audio file activated
    await db_session.refresh(audio)
    assert audio.is_active is True

    # Balances updated accurately
    c1_after = (
        await client.get(f"/v1/customers/{c1['id']}", headers=auth_headers)
    ).json()
    c2_after = (
        await client.get(f"/v1/customers/{c2['id']}", headers=auth_headers)
    ).json()
    assert c1_after["outstanding_balance"] == "100.00"
    assert c2_after["outstanding_balance"] == "80.00"

    # Full replay returns 200 OK with identical transaction IDs
    replay = await client.post(
        "/v1/transactions/customer/batch",
        headers=auth_headers,
        json=batch_payload,
    )
    assert replay.status_code == 200
    assert [row["id"] for row in replay.json()] == [row["id"] for row in data]


async def test_customer_transactions_batch_is_atomic_on_error(
    client: AsyncClient,
    auth_headers: dict[str, str],
    other_auth_headers: dict[str, str],
) -> None:
    c1 = (
        await client.post(
            "/v1/customers", headers=auth_headers, json={"name": "Atomic Cust"}
        )
    ).json()
    other_c = (
        await client.post(
            "/v1/customers", headers=other_auth_headers, json={"name": "Other Cust"}
        )
    ).json()

    resp = await client.post(
        "/v1/transactions/customer/batch",
        headers=auth_headers,
        json={
            "items": [
                {
                    "customer_id": c1["id"],
                    "type": "credit_given",
                    "amount": "100.00",
                    "idempotency_key": "atomic-1",
                },
                {
                    "customer_id": other_c["id"],
                    "type": "credit_given",
                    "amount": "50.00",
                    "idempotency_key": "atomic-2",
                },
            ]
        },
    )
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "customer_not_found"

    # First item must NOT have been committed
    c1_after = (
        await client.get(f"/v1/customers/{c1['id']}", headers=auth_headers)
    ).json()
    assert c1_after["outstanding_balance"] == "0.00"
    txs = (
        await client.get(
            f"/v1/transactions/customer?customer_id={c1['id']}", headers=auth_headers
        )
    ).json()
    assert txs == []


async def test_supplier_transactions_batch_and_validation(
    client: AsyncClient,
    auth_headers: dict[str, str],
) -> None:
    empty_resp = await client.post(
        "/v1/transactions/supplier/batch",
        headers=auth_headers,
        json={"items": []},
    )
    assert empty_resp.status_code == 422

    s1 = (
        await client.post(
            "/v1/suppliers", headers=auth_headers, json={"name": "Batch Supplier"}
        )
    ).json()

    resp = await client.post(
        "/v1/transactions/supplier/batch",
        headers=auth_headers,
        json={
            "items": [
                {
                    "supplier_id": s1["id"],
                    "type": "credit_received",
                    "amount": "500.00",
                    "idempotency_key": "batch-s-1",
                },
                {
                    "supplier_id": s1["id"],
                    "type": "payment_made",
                    "amount": "200.00",
                    "idempotency_key": "batch-s-2",
                },
            ]
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    assert len(data) == 2
    assert data[0]["balance_after"] == "500.00"
    assert data[1]["balance_after"] == "300.00"

    s1_after = (
        await client.get(f"/v1/suppliers/{s1['id']}", headers=auth_headers)
    ).json()
    assert s1_after["outstanding_balance"] == "300.00"
