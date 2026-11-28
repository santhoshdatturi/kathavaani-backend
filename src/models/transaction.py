from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import Column, Numeric, UniqueConstraint
from sqlmodel import Field, SQLModel


class TransactionType(StrEnum):
    CREDIT_GIVEN = "credit_given"
    PAYMENT_RECEIVED = "payment_received"


class TransactionBase(SQLModel):
    customer_id: UUID = Field(foreign_key="customers.id", index=True, nullable=False)
    type: TransactionType = Field(nullable=False)
    amount: Decimal = Field(
        gt=0,
        sa_column=Column(Numeric(12, 2), nullable=False),
    )
    note: str | None = Field(default=None, max_length=500)
    audio_file_id: UUID | None = Field(
        default=None,
        foreign_key="stored_files.id",
        nullable=True,
    )


class Transaction(TransactionBase, table=True):
    __tablename__ = "transactions"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "idempotency_key",
            name="uq_transactions_user_idempotency_key",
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


class TransactionCreate(TransactionBase):
    idempotency_key: str = Field(min_length=1, max_length=128)


class TransactionRead(TransactionBase):
    id: UUID
    idempotency_key: str
    balance_after: Decimal
    created_at: datetime
