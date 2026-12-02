from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID, uuid4

from pydantic import BaseModel
from sqlalchemy import Column, Numeric, UniqueConstraint
from sqlmodel import Field, SQLModel

from src.models.ledger_party import PartyKind


class CustomerTransactionType(StrEnum):
    CREDIT_GIVEN = "credit_given"
    PAYMENT_RECEIVED = "payment_received"


class SupplierTransactionType(StrEnum):
    CREDIT_RECEIVED = "credit_received"
    PAYMENT_MADE = "payment_made"


class LedgerTransactionBase(SQLModel):
    amount: Decimal = Field(
        gt=0,
        sa_type=Numeric(12, 2),
        nullable=False,
    )
    note: str | None = Field(default=None, max_length=500)
    audio_file_id: UUID | None = Field(
        default=None,
        foreign_key="stored_files.id",
        nullable=True,
    )


class CustomerTransactionBase(LedgerTransactionBase):
    customer_id: UUID = Field(foreign_key="customers.id", index=True, nullable=False)
    type: CustomerTransactionType = Field(nullable=False)


class CustomerTransaction(CustomerTransactionBase, table=True):
    __tablename__ = "customer_transactions"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "idempotency_key",
            name="uq_customer_transactions_user_idempotency_key",
        ),
    )

    id: UUID = Field(default_factory=uuid4, primary_key=True, index=True)
    user_id: str = Field(foreign_key="users.id", index=True, nullable=False)
    idempotency_key: str = Field(min_length=1, max_length=128, nullable=False)
    balance_after: Decimal = Field(
        sa_column=Column(Numeric(12, 2), nullable=False),
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC), nullable=False
    )


class CustomerTransactionCreate(CustomerTransactionBase):
    idempotency_key: str = Field(min_length=1, max_length=128)


class CustomerTransactionBatchCreate(BaseModel):
    items: list[CustomerTransactionCreate] = Field(min_length=1, max_length=100)


class CustomerTransactionRead(CustomerTransactionBase):
    id: UUID
    idempotency_key: str
    balance_after: Decimal
    created_at: datetime


class SupplierTransactionBase(LedgerTransactionBase):
    supplier_id: UUID = Field(foreign_key="suppliers.id", index=True, nullable=False)
    type: SupplierTransactionType = Field(nullable=False)


class SupplierTransaction(SupplierTransactionBase, table=True):
    __tablename__ = "supplier_transactions"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "idempotency_key",
            name="uq_supplier_transactions_user_idempotency_key",
        ),
    )

    id: UUID = Field(default_factory=uuid4, primary_key=True, index=True)
    user_id: str = Field(foreign_key="users.id", index=True, nullable=False)
    idempotency_key: str = Field(min_length=1, max_length=128, nullable=False)
    balance_after: Decimal = Field(
        sa_column=Column(Numeric(12, 2), nullable=False),
    )
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC), nullable=False
    )


class SupplierTransactionCreate(SupplierTransactionBase):
    idempotency_key: str = Field(min_length=1, max_length=128)


class SupplierTransactionBatchCreate(BaseModel):
    items: list[SupplierTransactionCreate] = Field(min_length=1, max_length=100)


class SupplierTransactionRead(SupplierTransactionBase):
    id: UUID
    idempotency_key: str
    balance_after: Decimal
    created_at: datetime


class TransactionHistoryItem(BaseModel):
    id: UUID
    party_kind: PartyKind
    party_id: UUID
    party_name: str
    party_photo_file_id: UUID | None
    type: str
    amount: Decimal
    note: str | None
    created_at: datetime
