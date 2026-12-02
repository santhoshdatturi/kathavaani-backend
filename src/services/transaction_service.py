from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from src.core.errors import CustomerNotFound, NotFoundError, SupplierNotFound
from src.models.customer import Customer
from src.models.ledger_party import PartyKind
from src.models.supplier import Supplier
from src.models.transaction import (
    CustomerTransaction,
    CustomerTransactionCreate,
    CustomerTransactionType,
    SupplierTransaction,
    SupplierTransactionCreate,
    SupplierTransactionType,
    TransactionHistoryItem,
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


def _update_party_activity(party: Customer | Supplier, now: datetime) -> None:
    party.updated_at = now
    if now > party.last_txn_at:
        party.last_txn_at = now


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
    _update_party_activity(customer, now)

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
    _update_party_activity(supplier, now)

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


async def _create_batch_transactions[
    TTx: CustomerTransaction | SupplierTransaction,
    TParty: Customer | Supplier,
](
    db: AsyncSession,
    user_id: str,
    items: Sequence[CustomerTransactionCreate] | Sequence[SupplierTransactionCreate],
    *,
    tx_model: type[TTx],
    party_model: type[TParty],
    party_id_attr: str,
    credit_type: CustomerTransactionType | SupplierTransactionType,
    not_found_exc: type[NotFoundError],
) -> tuple[list[TTx], int]:
    """
    Records a batch of ledger transactions idempotently in a single transaction,
    using bulk lookups for idempotency keys, parties (with FOR UPDATE), and audio files.
    Returns (ordered_transactions, newly_created_count).
    """
    keys = list(dict.fromkeys(item.idempotency_key for item in items))
    existing_rows = (
        (
            await db.execute(
                select(tx_model).where(
                    col(tx_model.user_id) == user_id,
                    col(tx_model.idempotency_key).in_(keys),
                )
            )
        )
        .scalars()
        .all()
    )
    tx_by_key: dict[str, TTx] = {row.idempotency_key: row for row in existing_rows}

    pending_items: list[CustomerTransactionCreate | SupplierTransactionCreate] = []
    seen_pending_keys: set[str] = set()
    for item in items:
        if (
            item.idempotency_key in tx_by_key
            or item.idempotency_key in seen_pending_keys
        ):
            continue
        seen_pending_keys.add(item.idempotency_key)
        pending_items.append(item)

    if not pending_items:
        return [tx_by_key[item.idempotency_key] for item in items], 0

    party_ids = sorted({getattr(item, party_id_attr) for item in pending_items})
    parties_result = await db.execute(
        select(party_model)
        .where(
            col(party_model.user_id) == user_id,
            col(party_model.id).in_(party_ids),
            col(party_model.is_archived).is_(False),
        )
        .order_by(col(party_model.id))
        .with_for_update()
    )
    parties_by_id: dict[UUID, TParty] = {
        party.id: party for party in parties_result.scalars().all()
    }
    for pid in party_ids:
        if pid not in parties_by_id:
            raise not_found_exc(str(pid))

    audio_file_ids = [
        item.audio_file_id for item in pending_items if item.audio_file_id is not None
    ]
    if audio_file_ids:
        await storage_service.activate_owned_files(
            db, file_ids=audio_file_ids, user_id=user_id
        )

    now = datetime.now(UTC)
    new_transactions: list[TTx] = []
    for item in pending_items:
        party = parties_by_id[getattr(item, party_id_attr)]
        delta: Decimal = item.amount if item.type == credit_type else -item.amount
        new_balance = party.outstanding_balance + delta
        party.outstanding_balance = new_balance
        _update_party_activity(party, now)

        tx = tx_model(
            user_id=user_id,
            **{party_id_attr: party.id},
            type=item.type,  # type: ignore[arg-type]
            amount=item.amount,
            note=_clean_note(item.note),
            audio_file_id=item.audio_file_id,
            idempotency_key=item.idempotency_key,
            balance_after=new_balance,
            created_at=now,
        )
        new_transactions.append(tx)
        tx_by_key[item.idempotency_key] = tx

    db.add_all(new_transactions)
    await db.flush()
    return [tx_by_key[item.idempotency_key] for item in items], len(new_transactions)


async def create_customer_transactions_batch(
    db: AsyncSession,
    user_id: str,
    items: Sequence[CustomerTransactionCreate],
) -> tuple[list[CustomerTransaction], int]:
    """Records a batch of customer transactions atomically and idempotently."""
    return await _create_batch_transactions(
        db,
        user_id,
        items,
        tx_model=CustomerTransaction,
        party_model=Customer,
        party_id_attr="customer_id",
        credit_type=CustomerTransactionType.CREDIT_GIVEN,
        not_found_exc=CustomerNotFound,
    )


async def create_supplier_transactions_batch(
    db: AsyncSession,
    user_id: str,
    items: Sequence[SupplierTransactionCreate],
) -> tuple[list[SupplierTransaction], int]:
    """Records a batch of supplier transactions atomically and idempotently."""
    return await _create_batch_transactions(
        db,
        user_id,
        items,
        tx_model=SupplierTransaction,
        party_model=Supplier,
        party_id_attr="supplier_id",
        credit_type=SupplierTransactionType.CREDIT_RECEIVED,
        not_found_exc=SupplierNotFound,
    )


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


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


async def list_transactions(
    db: AsyncSession,
    user_id: str,
    *,
    party_kind: PartyKind | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[TransactionHistoryItem]:
    """Return transactions across customer and supplier ledgers, merged and sorted by time."""
    fetch_count = offset + limit
    items: list[TransactionHistoryItem] = []

    if party_kind is None or party_kind == PartyKind.CUSTOMER:
        cust_rows = list(
            (
                await db.execute(
                    select(CustomerTransaction, Customer)
                    .join(
                        Customer,
                        col(CustomerTransaction.customer_id) == col(Customer.id),
                    )
                    .where(col(CustomerTransaction.user_id) == user_id)
                    .order_by(col(CustomerTransaction.created_at).desc())
                    .limit(fetch_count)
                )
            ).all()
        )
        for ctx, cust in cust_rows:
            items.append(
                TransactionHistoryItem(
                    id=ctx.id,
                    party_kind=PartyKind.CUSTOMER,
                    party_id=cust.id,
                    party_name=cust.name,
                    party_photo_file_id=cust.photo_file_id,
                    type=ctx.type.value,
                    amount=ctx.amount,
                    note=ctx.note,
                    created_at=_as_utc(ctx.created_at),
                )
            )

    if party_kind is None or party_kind == PartyKind.SUPPLIER:
        sup_rows = list(
            (
                await db.execute(
                    select(SupplierTransaction, Supplier)
                    .join(
                        Supplier,
                        col(SupplierTransaction.supplier_id) == col(Supplier.id),
                    )
                    .where(col(SupplierTransaction.user_id) == user_id)
                    .order_by(col(SupplierTransaction.created_at).desc())
                    .limit(fetch_count)
                )
            ).all()
        )
        for stx, sup in sup_rows:
            items.append(
                TransactionHistoryItem(
                    id=stx.id,
                    party_kind=PartyKind.SUPPLIER,
                    party_id=sup.id,
                    party_name=sup.name,
                    party_photo_file_id=sup.photo_file_id,
                    type=stx.type.value,
                    amount=stx.amount,
                    note=stx.note,
                    created_at=_as_utc(stx.created_at),
                )
            )

    items.sort(key=lambda item: item.created_at, reverse=True)
    seen: set[tuple[PartyKind, UUID]] = set()
    unique: list[TransactionHistoryItem] = []
    for item in items:
        key = (item.party_kind, item.id)
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique[offset : offset + limit]
