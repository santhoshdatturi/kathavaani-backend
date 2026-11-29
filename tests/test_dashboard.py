from httpx import AsyncClient


async def test_dashboard_requires_authentication(client: AsyncClient) -> None:
    resp = await client.get("/v1/dashboard")
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "authentication_required"


async def test_dashboard_aggregates_balances_cashflow_and_top_parties(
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
            json={"name": "Suresh Reddy"},
        )
    ).json()
    s1 = (
        await client.post(
            "/v1/suppliers",
            headers=auth_headers,
            json={"name": "Subbayya Ltd"},
        )
    ).json()

    await client.post(
        "/v1/transactions/customer",
        headers=auth_headers,
        json={
            "customer_id": c1["id"],
            "type": "credit_given",
            "amount": "1500.00",
            "idempotency_key": "dash-c1-1",
        },
    )
    await client.post(
        "/v1/transactions/customer",
        headers=auth_headers,
        json={
            "customer_id": c1["id"],
            "type": "payment_received",
            "amount": "500.00",
            "idempotency_key": "dash-c1-2",
        },
    )
    await client.post(
        "/v1/transactions/customer",
        headers=auth_headers,
        json={
            "customer_id": c2["id"],
            "type": "payment_received",
            "amount": "200.00",
            "idempotency_key": "dash-c2-1",
        },
    )
    await client.post(
        "/v1/transactions/supplier",
        headers=auth_headers,
        json={
            "supplier_id": s1["id"],
            "type": "credit_received",
            "amount": "2000.00",
            "idempotency_key": "dash-s1-1",
        },
    )
    await client.post(
        "/v1/transactions/supplier",
        headers=auth_headers,
        json={
            "supplier_id": s1["id"],
            "type": "payment_made",
            "amount": "600.00",
            "idempotency_key": "dash-s1-2",
        },
    )

    resp = await client.get("/v1/dashboard?days=14", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()

    assert data["period_days"] == 14
    assert data["customer_receivable_total"] == "1000.00"
    assert data["customer_advance_total"] == "200.00"
    assert data["customers_with_dues_count"] == 1
    assert data["customers_total_count"] == 2
    assert data["supplier_payable_total"] == "1400.00"
    assert data["supplier_advance_total"] == "0.00"
    assert data["suppliers_with_dues_count"] == 1
    assert data["suppliers_total_count"] == 1
    # Net: (1000 - 200) - (1400 - 0) = -600.00
    assert data["net_position"] == "-600.00"

    assert data["period_credit_given"] == "1500.00"
    assert data["period_payment_received"] == "700.00"
    assert data["period_credit_received"] == "2000.00"
    assert data["period_payment_made"] == "600.00"
    assert data["period_tx_count"] == 5

    assert len(data["daily_cashflow"]) == 14
    assert [c["id"] for c in data["top_customers"]] == [c1["id"]]
    assert [s["id"] for s in data["top_suppliers"]] == [s1["id"]]
    assert "recent_transactions" not in data
