import asyncio
from uuid import UUID

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.file import StoredFile


async def test_customers_require_authentication(client: AsyncClient) -> None:
    resp = await client.get("/v1/customers")
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "authentication_required"


async def test_customer_crud_ownership_and_soft_archive(
    client: AsyncClient,
    auth_headers: dict[str, str],
    other_auth_headers: dict[str, str],
) -> None:
    create_resp = await client.post(
        "/v1/customers",
        headers=auth_headers,
        json={
            "name": "Ramesh Kumar",
            "phone": "9876543210",
            "aliases": ["Temple Ramesh", "temple ramesh"],
        },
    )
    assert create_resp.status_code == 201
    created = create_resp.json()
    customer_id = created["id"]
    assert created["name"] == "Ramesh Kumar"
    assert created["outstanding_balance"] == "0.00"
    assert created["aliases"] == ["Temple Ramesh"]
    assert created["is_archived"] is False

    # Other user cannot read, update, or archive
    other_get = await client.get(
        f"/v1/customers/{customer_id}", headers=other_auth_headers
    )
    assert other_get.status_code == 404
    assert other_get.json()["error"]["code"] == "customer_not_found"

    # Update customer
    patch_resp = await client.patch(
        f"/v1/customers/{customer_id}",
        headers=auth_headers,
        json={"phone": "9998887776"},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["phone"] == "9998887776"

    # Soft archive hides from active list & resolution, but GET by ID still preserves record
    del_resp = await client.delete(f"/v1/customers/{customer_id}", headers=auth_headers)
    assert del_resp.status_code == 204

    list_active = await client.get("/v1/customers", headers=auth_headers)
    assert list_active.status_code == 200
    assert list_active.json() == []

    list_all = await client.get(
        "/v1/customers?include_archived=true", headers=auth_headers
    )
    assert len(list_all.json()) == 1
    assert list_all.json()[0]["is_archived"] is True


async def test_customer_photo_ownership_validation(
    client: AsyncClient,
    db_session: AsyncSession,
    auth_headers: dict[str, str],
    other_auth_headers: dict[str, str],
) -> None:
    # Ensure user 1 exists and owns a StoredFile
    await client.post("/v1/auth/session", headers=auth_headers)
    photo = StoredFile(
        filename="ramesh.jpg",
        content_type="image/jpeg",
        object_key="uploads/clerk_user_1/ramesh.jpg",
        uploaded_by_id="clerk_user_1",
        is_active=True,
    )
    db_session.add(photo)
    await db_session.commit()
    await db_session.refresh(photo)

    # Other user cannot attach user 1's photo
    forbidden_resp = await client.post(
        "/v1/customers",
        headers=other_auth_headers,
        json={"name": "Suresh", "photo_file_id": str(photo.id)},
    )
    assert forbidden_resp.status_code == 404
    assert forbidden_resp.json()["error"]["code"] == "file_not_found"

    # Owner can attach their own photo
    ok_resp = await client.post(
        "/v1/customers",
        headers=auth_headers,
        json={"name": "Suresh", "photo_file_id": str(photo.id)},
    )
    assert ok_resp.status_code == 201
    assert UUID(ok_resp.json()["photo_file_id"]) == photo.id


async def test_deterministic_entity_resolution_and_alias_learning(
    client: AsyncClient,
    auth_headers: dict[str, str],
) -> None:
    c1 = (
        await client.post(
            "/v1/customers",
            headers=auth_headers,
            json={"name": "Ramesh Kumar", "phone": "9000011111"},
        )
    ).json()
    c2 = (
        await client.post(
            "/v1/customers",
            headers=auth_headers,
            json={"name": "Ramesh Reddy", "aliases": ["Near Temple"]},
        )
    ).json()

    # 1. Ambiguous query matches both Rameshes
    ambig = (
        await client.post(
            "/v1/customers/resolve",
            headers=auth_headers,
            json={"query": "Ramesh"},
        )
    ).json()
    assert ambig["status"] == "ambiguous"
    assert len(ambig["candidates"]) == 2

    # 2. Disambiguating with alias token resolves uniquely
    by_token = (
        await client.post(
            "/v1/customers/resolve",
            headers=auth_headers,
            json={"query": "Ramesh temple"},
        )
    ).json()
    assert by_token["status"] == "matched"
    assert by_token["customer"]["id"] == c2["id"]
    assert by_token["matched_by"] == "tokens"

    # 3. Learn alias and resolve by alias
    alias_resp = await client.post(
        f"/v1/customers/{c2['id']}/aliases",
        headers=auth_headers,
        json={"alias": "Temple Ramesh"},
    )
    assert alias_resp.status_code == 200
    assert "Temple Ramesh" in alias_resp.json()["aliases"]

    by_alias = (
        await client.post(
            "/v1/customers/resolve",
            headers=auth_headers,
            json={"query": "Temple Ramesh"},
        )
    ).json()
    assert by_alias["status"] == "matched"
    assert by_alias["customer"]["id"] == c2["id"]
    assert by_alias["matched_by"] == "alias"

    # 4. Phone resolution
    by_phone = (
        await client.post(
            "/v1/customers/resolve",
            headers=auth_headers,
            json={"query": "9000011111"},
        )
    ).json()
    assert by_phone["status"] == "matched"
    assert by_phone["customer"]["id"] == c1["id"]
    assert by_phone["matched_by"] == "phone"

    # 5. Typo resolution ("Ramesh Redy" and full-typo "Ramsh Redy")
    for typo_query in ("Ramesh Redy", "Ramsh Redy"):
        by_typo = (
            await client.post(
                "/v1/customers/resolve",
                headers=auth_headers,
                json={"query": typo_query},
            )
        ).json()
        assert by_typo["status"] == "matched"
        assert by_typo["customer"]["id"] == c2["id"]
        assert by_typo["matched_by"] == "fuzzy"

    # 6. First-name phonetic spelling variant against full name ("Santosh" -> "Santhosh Datturi")
    c3 = (
        await client.post(
            "/v1/customers",
            headers=auth_headers,
            json={"name": "Santhosh Datturi"},
        )
    ).json()
    by_phonetic = (
        await client.post(
            "/v1/customers/resolve",
            headers=auth_headers,
            json={"query": "Santosh"},
        )
    ).json()
    assert by_phonetic["status"] == "matched"
    assert by_phonetic["customer"]["id"] == c3["id"]
    assert by_phonetic["matched_by"] == "fuzzy"

    # 7. Manual list search fallback ("/v1/customers/search?query=Santosh" -> "Santhosh Datturi")
    search_resp = await client.get(
        "/v1/customers/search",
        headers=auth_headers,
        params={"query": "Santosh"},
    )
    assert search_resp.status_code == 200
    assert [c["id"] for c in search_resp.json()] == [c3["id"]]

    # 8. Fuzzy ambiguity caps returned candidates to top 5
    for idx in range(1, 7):
        await client.post(
            "/v1/customers",
            headers=auth_headers,
            json={"name": f"Mahesh Babu {idx}"},
        )
    capped = (
        await client.post(
            "/v1/customers/resolve",
            headers=auth_headers,
            json={"query": "Maheshh"},
        )
    ).json()
    assert capped["status"] == "ambiguous"
    assert len(capped["candidates"]) == 5


async def test_customers_list_sorted_by_last_txn_at_while_search_stays_alphabetical(
    client: AsyncClient,
    auth_headers: dict[str, str],
) -> None:
    alpha = (
        await client.post(
            "/v1/customers",
            headers=auth_headers,
            json={"name": "Alpha Customer"},
        )
    ).json()
    await asyncio.sleep(0.02)
    beta = (
        await client.post(
            "/v1/customers",
            headers=auth_headers,
            json={"name": "Beta Customer"},
        )
    ).json()
    await asyncio.sleep(0.02)
    gamma = (
        await client.post(
            "/v1/customers",
            headers=auth_headers,
            json={"name": "Gamma Customer"},
        )
    ).json()

    assert alpha["last_txn_at"] == alpha["created_at"]
    assert alpha["last_txn_at"] == alpha["updated_at"]

    # No transactions yet: newest created_at/last_txn_at comes first
    initial_ids = [
        c["id"]
        for c in (await client.get("/v1/customers", headers=auth_headers)).json()
    ]
    assert initial_ids == [gamma["id"], beta["id"], alpha["id"]]

    # Profile PATCH must not change last_txn_at or promote alpha above newer parties
    await asyncio.sleep(0.02)
    patched = (
        await client.patch(
            f"/v1/customers/{alpha['id']}",
            headers=auth_headers,
            json={"phone": "9999900000"},
        )
    ).json()
    assert patched["last_txn_at"] == alpha["last_txn_at"]
    after_patch_ids = [
        c["id"]
        for c in (await client.get("/v1/customers", headers=auth_headers)).json()
    ]
    assert after_patch_ids == [gamma["id"], beta["id"], alpha["id"]]

    # Recording a transaction sets last_txn_at and moves alpha to the top
    await asyncio.sleep(0.02)
    tx_resp = await client.post(
        "/v1/transactions/customer",
        headers=auth_headers,
        json={
            "customer_id": alpha["id"],
            "type": "credit_given",
            "amount": "150.00",
            "idempotency_key": "sort-cust-1",
        },
    )
    assert tx_resp.status_code == 201

    after_tx = (await client.get("/v1/customers", headers=auth_headers)).json()
    assert [c["id"] for c in after_tx] == [alpha["id"], gamma["id"], beta["id"]]
    assert after_tx[0]["last_txn_at"] >= alpha["last_txn_at"]

    # Search (/v1/customers/search?query=...) stays alphabetical rather than sorting by last_txn_at
    searched = (
        await client.get(
            "/v1/customers/search",
            headers=auth_headers,
            params={"query": "Customer"},
        )
    ).json()
    assert [c["id"] for c in searched] == [alpha["id"], beta["id"], gamma["id"]]

    searched_beta_gamma = (
        await client.get(
            "/v1/customers/search",
            headers=auth_headers,
            params={"query": "a"},
        )
    ).json()
    assert [c["name"] for c in searched_beta_gamma] == [
        "Alpha Customer",
        "Beta Customer",
        "Gamma Customer",
    ]


async def test_resolve_multiple_customers_sharing_name_token(
    client: AsyncClient,
    auth_headers: dict[str, str],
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

    resp = (
        await client.post(
            "/v1/customers/resolve",
            headers=auth_headers,
            json={"query": "Venkatesh"},
        )
    ).json()

    assert resp["status"] == "ambiguous"
    assert resp["customer"] is None
    candidate_ids = {c["id"] for c in resp["candidates"]}
    assert candidate_ids == {c1["id"], c2["id"]}
