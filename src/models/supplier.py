from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import Column, Numeric
from sqlmodel import Field, SQLModel

from src.models.ledger_party import (
    EntityResolutionStatus,
    PartyBase,
    PartyUpdate,
)


class SupplierBase(PartyBase):
    pass


class Supplier(SupplierBase, table=True):
    __tablename__ = "suppliers"

    id: UUID = Field(default_factory=uuid4, primary_key=True, index=True)
    user_id: str = Field(foreign_key="users.id", index=True, nullable=False)
    outstanding_balance: Decimal = Field(
        default=Decimal("0.00"),
        sa_column=Column(Numeric(12, 2), nullable=False, server_default="0.00"),
    )
    is_archived: bool = Field(default=False, index=True, nullable=False)
    last_txn_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC), index=True, nullable=False
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC), nullable=False
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC), nullable=False
    )


class SupplierCreate(SupplierBase):
    pass


class SupplierUpdate(PartyUpdate):
    pass


class SupplierRead(SupplierBase):
    id: UUID
    outstanding_balance: Decimal
    is_archived: bool
    last_txn_at: datetime
    created_at: datetime
    updated_at: datetime


class SupplierResolutionResult(SQLModel):
    status: EntityResolutionStatus
    supplier: SupplierRead | None = None
    candidates: list[SupplierRead] = Field(default_factory=list)
    matched_by: str | None = None
