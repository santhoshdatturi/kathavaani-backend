from httpx import AsyncClient


async def test_suppliers_and_supplier_transactions_require_auth(
    client: AsyncClient,
) -> None:
    assert (await client.get("/v1/suppliers")).status_code == 401
    assert (await client.get("/v1/supplier-transactions")).status_code == 401


async def test_supplier_crud_resolution_and_transactions_isolated_from_customers(
    client: AsyncClient,
    auth_headers: dict[str, str],
    other_auth_headers: dict[str, str],
) -> None:
    # Create customer & supplier with similar names to verify strict separation
    customer = (
        await client.post(
            "/v1/customers",
            headers=auth_headers,
            json={"name": "Lakshmi Traders"},
        )
    ).json()
    supplier = (
        await client.post(
            "/v1/suppliers",
            headers=auth_headers,
            json={
                "name": "Lakshmi Rice Mill",
                "phone": "9888877777",
                "aliases": ["rice supplier"],
            },
        )
    ).json()
    supplier_id = supplier["id"]
    assert supplier["outstanding_balance"] == "0.00"

    # Other user cannot access supplier
    other_resp = await client.get(
        f"/v1/suppliers/{supplier_id}", headers=other_auth_headers
    )
    assert other_resp.status_code == 404
    assert other_resp.json()["error"]["code"] == "supplier_not_found"

    # Resolve supplier by alias
    resolved = (
        await client.post(
            "/v1/suppliers/resolve",
            headers=auth_headers,
            json={"query": "rice supplier"},
        )
    ).json()
    assert resolved["status"] == "matched"
    assert resolved["supplier"]["id"] == supplier_id

    # Record credit_received (+2000.00 owed to supplier)
    t1 = await client.post(
        "/v1/supplier-transactions",
        headers=auth_headers,
        json={
            "supplier_id": supplier_id,
            "type": "credit_received",
            "amount": "2000.00",
            "note": "10 rice bags",
            "idempotency_key": "sup-tx-1",
        },
    )
    assert t1.status_code == 201
    assert t1.json()["balance_after"] == "2000.00"

    # Idempotent replay returns 200 without duplicating
    t1_replay = await client.post(
        "/v1/supplier-transactions",
        headers=auth_headers,
        json={
            "supplier_id": supplier_id,
            "type": "credit_received",
            "amount": "2000.00",
            "idempotency_key": "sup-tx-1",
        },
    )
    assert t1_replay.status_code == 200
    assert t1_replay.json()["id"] == t1.json()["id"]

    # Record payment_made (-750.00)
    t2 = await client.post(
        "/v1/supplier-transactions",
        headers=auth_headers,
        json={
            "supplier_id": supplier_id,
            "type": "payment_made",
            "amount": "750.00",
            "idempotency_key": "sup-tx-2",
        },
    )
    assert t2.status_code == 201
    assert t2.json()["balance_after"] == "1250.00"

    # Supplier balance updated; customer balance remains untouched at 0.00
    s_after = (
        await client.get(f"/v1/suppliers/{supplier_id}", headers=auth_headers)
    ).json()
    c_after = (
        await client.get(f"/v1/customers/{customer['id']}", headers=auth_headers)
    ).json()
    assert s_after["outstanding_balance"] == "1250.00"
    assert c_after["outstanding_balance"] == "0.00"

    # Soft archive supplier
    assert (
        await client.delete(f"/v1/suppliers/{supplier_id}", headers=auth_headers)
    ).status_code == 204
    assert (await client.get("/v1/suppliers", headers=auth_headers)).json() == []
