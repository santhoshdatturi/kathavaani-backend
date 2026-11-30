from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from src.core.errors import SupplierNotFound
from src.models.supplier import (
    Supplier,
    SupplierCreate,
    SupplierRead,
    SupplierResolutionResult,
    SupplierUpdate,
)
from src.services import party_service


async def get_owned_supplier(
    db: AsyncSession,
    user_id: str,
    supplier_id: UUID,
    *,
    include_archived: bool = False,
) -> Supplier:
    return await party_service.get_owned_party(
        db,
        Supplier,
        user_id,
        supplier_id,
        not_found_exc=SupplierNotFound,
        include_archived=include_archived,
    )


async def create_supplier(
    db: AsyncSession,
    user_id: str,
    payload: SupplierCreate,
) -> Supplier:
    return await party_service.create_party(db, Supplier, user_id, payload)


async def update_supplier(
    db: AsyncSession,
    user_id: str,
    supplier_id: UUID,
    payload: SupplierUpdate,
) -> Supplier:
    return await party_service.update_party(
        db,
        Supplier,
        user_id,
        supplier_id,
        payload,
        not_found_exc=SupplierNotFound,
    )


async def learn_supplier_alias(
    db: AsyncSession,
    user_id: str,
    supplier_id: UUID,
    alias: str,
) -> Supplier:
    return await party_service.learn_party_alias(
        db,
        Supplier,
        user_id,
        supplier_id,
        alias,
        not_found_exc=SupplierNotFound,
    )


async def list_suppliers(
    db: AsyncSession,
    user_id: str,
    *,
    include_archived: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> list[Supplier]:
    return await party_service.list_parties(
        db,
        Supplier,
        user_id,
        include_archived=include_archived,
        limit=limit,
        offset=offset,
    )


async def search_suppliers(
    db: AsyncSession,
    user_id: str,
    *,
    query: str | None = None,
    include_archived: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> list[Supplier]:
    return await party_service.search_parties(
        db,
        Supplier,
        user_id,
        query=query,
        include_archived=include_archived,
        limit=limit,
        offset=offset,
    )


async def resolve_supplier(
    db: AsyncSession,
    user_id: str,
    query: str,
) -> SupplierResolutionResult:
    status_val, matched, candidates, matched_by = await party_service.resolve_party(
        db, Supplier, user_id, query
    )
    return SupplierResolutionResult(
        status=status_val,
        supplier=SupplierRead.model_validate(matched) if matched is not None else None,
        candidates=[SupplierRead.model_validate(c) for c in candidates],
        matched_by=matched_by,
    )
