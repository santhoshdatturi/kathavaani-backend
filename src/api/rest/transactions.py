from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.dependencies import get_current_user_id
from src.infrastructure.database import get_db_session
from src.models.ledger_party import PartyKind
from src.models.transaction import (
    CustomerTransaction,
    CustomerTransactionBatchCreate,
    CustomerTransactionCreate,
    CustomerTransactionRead,
    SupplierTransaction,
    SupplierTransactionBatchCreate,
    SupplierTransactionCreate,
    SupplierTransactionRead,
    TransactionHistoryItem,
)
from src.services import auth_service, transaction_service

router = APIRouter(prefix="/transactions", tags=["Transactions"])


@router.post("/customer", status_code=status.HTTP_201_CREATED)
async def create_customer_transaction(
    payload: CustomerTransactionCreate,
    response: Response,
    current_user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> CustomerTransactionRead:
    await auth_service.ensure_user_exists(db, current_user_id, fetch_remote=False)
    transaction, created_new = await transaction_service.create_customer_transaction(
        db, current_user_id, payload
    )
    if not created_new:
        response.status_code = status.HTTP_200_OK
    return CustomerTransactionRead.model_validate(transaction)


@router.post("/customer/batch", status_code=status.HTTP_201_CREATED)
async def create_customer_transactions_batch(
    payload: CustomerTransactionBatchCreate,
    response: Response,
    current_user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[CustomerTransactionRead]:
    await auth_service.ensure_user_exists(db, current_user_id, fetch_remote=False)
    (
        transactions,
        created_count,
    ) = await transaction_service.create_customer_transactions_batch(
        db, current_user_id, payload.items
    )
    if created_count == 0:
        response.status_code = status.HTTP_200_OK
    return [CustomerTransactionRead.model_validate(t) for t in transactions]


@router.get("/customer")
async def list_customer_transactions(
    current_user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    customer_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[CustomerTransactionRead]:
    transactions = await transaction_service.list_party_transactions(
        db,
        CustomerTransaction,
        current_user_id,
        party_field="customer_id",
        party_id=customer_id,
        limit=limit,
        offset=offset,
    )
    return [CustomerTransactionRead.model_validate(t) for t in transactions]


@router.post("/supplier", status_code=status.HTTP_201_CREATED)
async def create_supplier_transaction(
    payload: SupplierTransactionCreate,
    response: Response,
    current_user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> SupplierTransactionRead:
    await auth_service.ensure_user_exists(db, current_user_id, fetch_remote=False)
    transaction, created_new = await transaction_service.create_supplier_transaction(
        db, current_user_id, payload
    )
    if not created_new:
        response.status_code = status.HTTP_200_OK
    return SupplierTransactionRead.model_validate(transaction)


@router.post("/supplier/batch", status_code=status.HTTP_201_CREATED)
async def create_supplier_transactions_batch(
    payload: SupplierTransactionBatchCreate,
    response: Response,
    current_user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[SupplierTransactionRead]:
    await auth_service.ensure_user_exists(db, current_user_id, fetch_remote=False)
    (
        transactions,
        created_count,
    ) = await transaction_service.create_supplier_transactions_batch(
        db, current_user_id, payload.items
    )
    if created_count == 0:
        response.status_code = status.HTTP_200_OK
    return [SupplierTransactionRead.model_validate(t) for t in transactions]


@router.get("/supplier")
async def list_supplier_transactions(
    current_user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    supplier_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[SupplierTransactionRead]:
    transactions = await transaction_service.list_party_transactions(
        db,
        SupplierTransaction,
        current_user_id,
        party_field="supplier_id",
        party_id=supplier_id,
        limit=limit,
        offset=offset,
    )
    return [SupplierTransactionRead.model_validate(t) for t in transactions]


@router.get("")
async def get_history(
    current_user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    party_kind: PartyKind | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[TransactionHistoryItem]:
    return await transaction_service.list_transactions(
        db,
        current_user_id,
        party_kind=party_kind,
        limit=limit,
        offset=offset,
    )
