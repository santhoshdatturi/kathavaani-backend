from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.dependencies import get_current_user_id
from src.infrastructure.database import get_db_session
from src.models.ledger_party import EntityResolutionRequest, PartyAliasCreate
from src.models.supplier import (
    SupplierCreate,
    SupplierRead,
    SupplierResolutionResult,
    SupplierUpdate,
)
from src.services import auth_service, supplier_service

router = APIRouter(prefix="/suppliers", tags=["Suppliers"])


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_supplier(
    payload: SupplierCreate,
    current_user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> SupplierRead:
    await auth_service.ensure_user_exists(db, current_user_id, fetch_remote=False)
    supplier = await supplier_service.create_supplier(db, current_user_id, payload)
    return SupplierRead.model_validate(supplier)


@router.get("")
async def list_suppliers(
    current_user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    include_archived: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[SupplierRead]:
    suppliers = await supplier_service.list_suppliers(
        db,
        current_user_id,
        include_archived=include_archived,
        limit=limit,
        offset=offset,
    )
    return [SupplierRead.model_validate(s) for s in suppliers]


@router.get("/search")
async def search_suppliers(
    query: Annotated[str, Query(min_length=1, max_length=120)],
    current_user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    include_archived: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[SupplierRead]:
    suppliers = await supplier_service.search_suppliers(
        db,
        current_user_id,
        query=query,
        include_archived=include_archived,
        limit=limit,
        offset=offset,
    )
    return [SupplierRead.model_validate(s) for s in suppliers]


@router.post("/resolve")
async def resolve_supplier(
    payload: EntityResolutionRequest,
    current_user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> SupplierResolutionResult:
    return await supplier_service.resolve_supplier(
        db,
        current_user_id,
        payload.query,
    )


@router.get("/{supplier_id}")
async def get_supplier(
    supplier_id: UUID,
    current_user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> SupplierRead:
    supplier = await supplier_service.get_owned_supplier(
        db, current_user_id, supplier_id, include_archived=True
    )
    return SupplierRead.model_validate(supplier)


@router.patch("/{supplier_id}")
async def update_supplier(
    supplier_id: UUID,
    payload: SupplierUpdate,
    current_user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> SupplierRead:
    supplier = await supplier_service.update_supplier(
        db, current_user_id, supplier_id, payload
    )
    return SupplierRead.model_validate(supplier)


@router.post("/{supplier_id}/aliases")
async def add_supplier_alias(
    supplier_id: UUID,
    payload: PartyAliasCreate,
    current_user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> SupplierRead:
    supplier = await supplier_service.learn_supplier_alias(
        db, current_user_id, supplier_id, payload.alias
    )
    return SupplierRead.model_validate(supplier)


@router.delete("/{supplier_id}", status_code=status.HTTP_204_NO_CONTENT)
async def archive_supplier(
    supplier_id: UUID,
    current_user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    supplier = await supplier_service.get_owned_supplier(
        db, current_user_id, supplier_id
    )
    supplier.is_archived = True
    supplier.updated_at = datetime.now(UTC)
    await db.flush()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
