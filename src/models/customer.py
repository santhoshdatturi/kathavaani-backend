from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import JSON, Column, Numeric
from sqlmodel import Field, SQLModel


class EntityResolutionStatus(StrEnum):
    MATCHED = "matched"
    AMBIGUOUS = "ambiguous"
    NOT_FOUND = "not_found"


class CustomerBase(SQLModel):
    name: str = Field(min_length=1, max_length=120, index=True)
    phone: str | None = Field(default=None, max_length=20, index=True)
    notes: str | None = Field(default=None, max_length=500)
    aliases: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSON, nullable=False),
    )
    photo_file_id: UUID | None = Field(
        default=None,
        foreign_key="stored_files.id",
        nullable=True,
    )


class Customer(CustomerBase, table=True):
    __tablename__ = "customers"

    id: UUID = Field(default_factory=uuid4, primary_key=True, index=True)
    user_id: str = Field(foreign_key="users.id", index=True, nullable=False)
    outstanding_balance: Decimal = Field(
        default=Decimal("0.00"),
        sa_column=Column(Numeric(12, 2), nullable=False, server_default="0.00"),
    )
    is_archived: bool = Field(default=False, index=True, nullable=False)
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC), nullable=False
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC), nullable=False
    )


class CustomerCreate(CustomerBase):
    pass


class CustomerUpdate(SQLModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    phone: str | None = Field(default=None, max_length=20)
    notes: str | None = Field(default=None, max_length=500)
    aliases: list[str] | None = None
    photo_file_id: UUID | None = None


class CustomerRead(CustomerBase):
    id: UUID
    outstanding_balance: Decimal
    is_archived: bool
    created_at: datetime
    updated_at: datetime


class CustomerAliasCreate(SQLModel):
    alias: str = Field(min_length=1, max_length=120)


class EntityResolutionRequest(SQLModel):
    query: str = Field(min_length=1, max_length=200)


class EntityResolutionResult(SQLModel):
    status: EntityResolutionStatus
    customer: CustomerRead | None = None
    candidates: list[CustomerRead] = Field(default_factory=list)
    matched_by: str | None = None
