from uuid import UUID

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.file import StoredFile


async def test_customer_transactions_require_auth(client: AsyncClient) -> None:
    resp = await client.get("/v1/customer-transactions")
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
        "/v1/customer-transactions",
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
        "/v1/customer-transactions",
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
        "/v1/customer-transactions",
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
            f"/v1/customer-transactions?customer_id={customer_id}", headers=auth_headers
        )
    ).json()
    assert len(list_own) == 2

    list_other = (
        await client.get("/v1/customer-transactions", headers=other_auth_headers)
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
        "/v1/customer-transactions",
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
        "/v1/customer-transactions",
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
