from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel


class DashboardCashflowPoint(BaseModel):
    date: str
    credit_given: Decimal
    payment_received: Decimal
    credit_received: Decimal
    payment_made: Decimal


class DashboardPartyRanking(BaseModel):
    id: UUID
    name: str
    phone: str | None
    photo_file_id: UUID | None
    outstanding_balance: Decimal


class DashboardSummary(BaseModel):
    period_days: int
    customer_receivable_total: Decimal
    customer_advance_total: Decimal
    customers_with_dues_count: int
    customers_total_count: int
    supplier_payable_total: Decimal
    supplier_advance_total: Decimal
    suppliers_with_dues_count: int
    suppliers_total_count: int
    net_position: Decimal
    period_credit_given: Decimal
    period_payment_received: Decimal
    period_credit_received: Decimal
    period_payment_made: Decimal
    period_tx_count: int
    daily_cashflow: list[DashboardCashflowPoint]
    top_customers: list[DashboardPartyRanking]
    top_suppliers: list[DashboardPartyRanking]
