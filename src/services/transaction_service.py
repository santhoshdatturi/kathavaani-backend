from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from src.models.transaction import (
    Transaction,
    TransactionCreate,
    TransactionType,
)
from src.services import customer_service, storage_service


async def create_transaction(
    db: AsyncSession,
    user_id: str,
    payload: TransactionCreate,
) -> tuple[Transaction, bool]:
    """
    Records a manual credit or payment transaction idempotently and updates
    Customer.outstanding_balance atomically within the request transaction.
    Returns (transaction, created_new).
    """
    existing_stmt = select(Transaction).where(
        col(Transaction.user_id) == user_id,
        col(Transaction.idempotency_key) == payload.idempotency_key,
    )
    existing = (await db.execute(existing_stmt)).scalar_one_or_none()
    if existing is not None:
        return existing, False

    customer = await customer_service.get_owned_customer(
        db, user_id, payload.customer_id
    )
    if payload.audio_file_id is not None:
        await storage_service.activate_owned_file(
            db, file_id=payload.audio_file_id, user_id=user_id
        )

    if payload.type == TransactionType.CREDIT_GIVEN:
        new_balance = customer.outstanding_balance + payload.amount
    else:
        new_balance = customer.outstanding_balance - payload.amount

    now = datetime.now(UTC)
    customer.outstanding_balance = new_balance
    customer.updated_at = now

    note = payload.note.strip() if payload.note is not None else None
    transaction = Transaction(
        user_id=user_id,
        customer_id=customer.id,
        type=payload.type,
        amount=payload.amount,
        note=note or None,
        audio_file_id=payload.audio_file_id,
        idempotency_key=payload.idempotency_key,
        balance_after=new_balance,
        created_at=now,
    )
    db.add(transaction)
    await db.flush()
    await db.refresh(transaction)
    return transaction, True


async def list_transactions(
    db: AsyncSession,
    user_id: str,
    *,
    customer_id: UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[Transaction]:
    stmt = select(Transaction).where(col(Transaction.user_id) == user_id)
    if customer_id is not None:
        stmt = stmt.where(col(Transaction.customer_id) == customer_id)
    stmt = stmt.order_by(col(Transaction.created_at).desc()).offset(offset).limit(limit)
    result = await db.execute(stmt)
    return list(result.scalars().all())
