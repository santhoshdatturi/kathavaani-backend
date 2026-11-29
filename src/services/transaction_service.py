from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from src.models.transaction import (
    CustomerTransaction,
    CustomerTransactionCreate,
    CustomerTransactionType,
    SupplierTransaction,
    SupplierTransactionCreate,
    SupplierTransactionType,
)
from src.services import customer_service, storage_service, supplier_service


async def _find_by_idempotency_key[TTx: CustomerTransaction | SupplierTransaction](
    db: AsyncSession,
    model: type[TTx],
    user_id: str,
    idempotency_key: str,
) -> TTx | None:
    stmt = select(model).where(
        col(model.user_id) == user_id,
        col(model.idempotency_key) == idempotency_key,
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def _activate_optional_audio(
    db: AsyncSession,
    *,
    user_id: str,
    audio_file_id: UUID | None,
) -> None:
    if audio_file_id is not None:
        await storage_service.activate_owned_file(
            db, file_id=audio_file_id, user_id=user_id
        )


def _clean_note(note: str | None) -> str | None:
    if note is None:
        return None
    stripped = note.strip()
    return stripped or None


async def create_customer_transaction(
    db: AsyncSession,
    user_id: str,
    payload: CustomerTransactionCreate,
) -> tuple[CustomerTransaction, bool]:
    """
    Records a customer credit or payment idempotently and updates
    Customer.outstanding_balance atomically.
    """
    existing = await _find_by_idempotency_key(
        db, CustomerTransaction, user_id, payload.idempotency_key
    )
    if existing is not None:
        return existing, False

    customer = await customer_service.get_owned_customer(
        db, user_id, payload.customer_id
    )
    await _activate_optional_audio(
        db, user_id=user_id, audio_file_id=payload.audio_file_id
    )

    delta: Decimal = (
        payload.amount
        if payload.type == CustomerTransactionType.CREDIT_GIVEN
        else -payload.amount
    )
    new_balance = customer.outstanding_balance + delta
    now = datetime.now(UTC)
    customer.outstanding_balance = new_balance
    customer.updated_at = now

    transaction = CustomerTransaction(
        user_id=user_id,
        customer_id=customer.id,
        type=payload.type,
        amount=payload.amount,
        note=_clean_note(payload.note),
        audio_file_id=payload.audio_file_id,
        idempotency_key=payload.idempotency_key,
        balance_after=new_balance,
        created_at=now,
    )
    db.add(transaction)
    await db.flush()
    await db.refresh(transaction)
    return transaction, True


async def create_supplier_transaction(
    db: AsyncSession,
    user_id: str,
    payload: SupplierTransactionCreate,
) -> tuple[SupplierTransaction, bool]:
    """
    Records a supplier credit or payment idempotently and updates
    Supplier.outstanding_balance (amount owed by shopkeeper) atomically.
    """
    existing = await _find_by_idempotency_key(
        db, SupplierTransaction, user_id, payload.idempotency_key
    )
    if existing is not None:
        return existing, False

    supplier = await supplier_service.get_owned_supplier(
        db, user_id, payload.supplier_id
    )
    await _activate_optional_audio(
        db, user_id=user_id, audio_file_id=payload.audio_file_id
    )

    delta: Decimal = (
        payload.amount
        if payload.type == SupplierTransactionType.CREDIT_RECEIVED
        else -payload.amount
    )
    new_balance = supplier.outstanding_balance + delta
    now = datetime.now(UTC)
    supplier.outstanding_balance = new_balance
    supplier.updated_at = now

    transaction = SupplierTransaction(
        user_id=user_id,
        supplier_id=supplier.id,
        type=payload.type,
        amount=payload.amount,
        note=_clean_note(payload.note),
        audio_file_id=payload.audio_file_id,
        idempotency_key=payload.idempotency_key,
        balance_after=new_balance,
        created_at=now,
    )
    db.add(transaction)
    await db.flush()
    await db.refresh(transaction)
    return transaction, True


async def list_party_transactions[TTx: CustomerTransaction | SupplierTransaction](
    db: AsyncSession,
    model: type[TTx],
    user_id: str,
    *,
    party_field: str | None = None,
    party_id: UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[TTx]:
    stmt = select(model).where(col(model.user_id) == user_id)
    if party_field is not None and party_id is not None:
        stmt = stmt.where(col(getattr(model, party_field)) == party_id)
    stmt = stmt.order_by(col(model.created_at).desc()).offset(offset).limit(limit)
    result = await db.execute(stmt)
    return list(result.scalars().all())
