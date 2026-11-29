from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from src.models.customer import Customer
from src.models.dashboard import (
    DashboardCashflowPoint,
    DashboardPartyRanking,
    DashboardSummary,
)
from src.models.supplier import Supplier
from src.models.transaction import (
    CustomerTransaction,
    CustomerTransactionType,
    SupplierTransaction,
    SupplierTransactionType,
)

_ZERO = Decimal("0.00")


def _summarize_parties(
    rows: list[Customer] | list[Supplier],
) -> tuple[Decimal, Decimal, int, list[DashboardPartyRanking]]:
    positive_total = _ZERO
    advance_total = _ZERO
    dues_count = 0
    positive_rows: list[Customer | Supplier] = []

    for row in rows:
        bal = row.outstanding_balance
        if bal > _ZERO:
            positive_total += bal
            dues_count += 1
            positive_rows.append(row)
        elif bal < _ZERO:
            advance_total += -bal

    positive_rows.sort(key=lambda r: r.outstanding_balance, reverse=True)
    top_five = [
        DashboardPartyRanking(
            id=r.id,
            name=r.name,
            phone=r.phone,
            photo_file_id=r.photo_file_id,
            outstanding_balance=r.outstanding_balance,
        )
        for r in positive_rows[:5]
    ]
    return positive_total, advance_total, dues_count, top_five


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


async def get_dashboard_summary(
    db: AsyncSession,
    user_id: str,
    *,
    days: int = 14,
) -> DashboardSummary:
    customers = list(
        (
            await db.execute(
                select(Customer).where(
                    col(Customer.user_id) == user_id,
                    col(Customer.is_archived).is_(False),
                )
            )
        )
        .scalars()
        .all()
    )
    suppliers = list(
        (
            await db.execute(
                select(Supplier).where(
                    col(Supplier.user_id) == user_id,
                    col(Supplier.is_archived).is_(False),
                )
            )
        )
        .scalars()
        .all()
    )

    cust_recv, cust_adv, cust_dues_cnt, top_customers = _summarize_parties(customers)
    sup_pay, sup_adv, sup_dues_cnt, top_suppliers = _summarize_parties(suppliers)
    net_position = (cust_recv - cust_adv) - (sup_pay - sup_adv)

    today = datetime.now(UTC).date()
    start_date = today - timedelta(days=days - 1)
    start_dt = datetime.combine(start_date, datetime.min.time(), tzinfo=UTC)

    buckets: dict[str, dict[str, Decimal]] = {
        (start_date + timedelta(days=offset)).isoformat(): {
            "credit_given": _ZERO,
            "payment_received": _ZERO,
            "credit_received": _ZERO,
            "payment_made": _ZERO,
        }
        for offset in range(days)
    }

    period_cust_txs = list(
        (
            await db.execute(
                select(CustomerTransaction)
                .where(
                    col(CustomerTransaction.user_id) == user_id,
                    col(CustomerTransaction.created_at) >= start_dt,
                )
                .order_by(col(CustomerTransaction.created_at).desc())
            )
        )
        .scalars()
        .all()
    )
    period_sup_txs = list(
        (
            await db.execute(
                select(SupplierTransaction)
                .where(
                    col(SupplierTransaction.user_id) == user_id,
                    col(SupplierTransaction.created_at) >= start_dt,
                )
                .order_by(col(SupplierTransaction.created_at).desc())
            )
        )
        .scalars()
        .all()
    )

    period_credit_given = _ZERO
    period_payment_received = _ZERO
    for tx in period_cust_txs:
        day_key = _as_utc(tx.created_at).date().isoformat()
        bucket = buckets.get(day_key)
        if tx.type == CustomerTransactionType.CREDIT_GIVEN:
            period_credit_given += tx.amount
            if bucket is not None:
                bucket["credit_given"] += tx.amount
        else:
            period_payment_received += tx.amount
            if bucket is not None:
                bucket["payment_received"] += tx.amount

    period_credit_received = _ZERO
    period_payment_made = _ZERO
    for tx in period_sup_txs:
        day_key = _as_utc(tx.created_at).date().isoformat()
        bucket = buckets.get(day_key)
        if tx.type == SupplierTransactionType.CREDIT_RECEIVED:
            period_credit_received += tx.amount
            if bucket is not None:
                bucket["credit_received"] += tx.amount
        else:
            period_payment_made += tx.amount
            if bucket is not None:
                bucket["payment_made"] += tx.amount

    daily_cashflow = [
        DashboardCashflowPoint(
            date=day_key,
            credit_given=vals["credit_given"],
            payment_received=vals["payment_received"],
            credit_received=vals["credit_received"],
            payment_made=vals["payment_made"],
        )
        for day_key, vals in sorted(buckets.items())
    ]

    return DashboardSummary(
        period_days=days,
        customer_receivable_total=cust_recv,
        customer_advance_total=cust_adv,
        customers_with_dues_count=cust_dues_cnt,
        customers_total_count=len(customers),
        supplier_payable_total=sup_pay,
        supplier_advance_total=sup_adv,
        suppliers_with_dues_count=sup_dues_cnt,
        suppliers_total_count=len(suppliers),
        net_position=net_position,
        period_credit_given=period_credit_given,
        period_payment_received=period_payment_received,
        period_credit_received=period_credit_received,
        period_payment_made=period_payment_made,
        period_tx_count=len(period_cust_txs) + len(period_sup_txs),
        daily_cashflow=daily_cashflow,
        top_customers=top_customers,
        top_suppliers=top_suppliers,
    )
