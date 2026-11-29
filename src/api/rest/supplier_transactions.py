from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.dependencies import get_current_user_id
from src.infrastructure.database import get_db_session
from src.models.transaction import (
    SupplierTransaction,
    SupplierTransactionCreate,
    SupplierTransactionRead,
)
from src.services import auth_service, transaction_service

router = APIRouter(prefix="/supplier-transactions", tags=["Supplier Transactions"])


@router.post("", status_code=status.HTTP_201_CREATED)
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


@router.get("")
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
