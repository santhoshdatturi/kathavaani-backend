from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from src.core.errors import CustomerNotFound
from src.models.customer import (
    Customer,
    CustomerCreate,
    CustomerRead,
    CustomerResolutionResult,
    CustomerUpdate,
)
from src.services import party_service


async def get_owned_customer(
    db: AsyncSession,
    user_id: str,
    customer_id: UUID,
    *,
    include_archived: bool = False,
) -> Customer:
    return await party_service.get_owned_party(
        db,
        Customer,
        user_id,
        customer_id,
        not_found_exc=CustomerNotFound,
        include_archived=include_archived,
    )


async def create_customer(
    db: AsyncSession,
    user_id: str,
    payload: CustomerCreate,
) -> Customer:
    return await party_service.create_party(db, Customer, user_id, payload)


async def update_customer(
    db: AsyncSession,
    user_id: str,
    customer_id: UUID,
    payload: CustomerUpdate,
) -> Customer:
    return await party_service.update_party(
        db,
        Customer,
        user_id,
        customer_id,
        payload,
        not_found_exc=CustomerNotFound,
    )


async def learn_customer_alias(
    db: AsyncSession,
    user_id: str,
    customer_id: UUID,
    alias: str,
) -> Customer:
    return await party_service.learn_party_alias(
        db,
        Customer,
        user_id,
        customer_id,
        alias,
        not_found_exc=CustomerNotFound,
    )


async def list_customers(
    db: AsyncSession,
    user_id: str,
    *,
    include_archived: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> list[Customer]:
    return await party_service.list_parties(
        db,
        Customer,
        user_id,
        include_archived=include_archived,
        limit=limit,
        offset=offset,
    )


async def search_customers(
    db: AsyncSession,
    user_id: str,
    *,
    query: str | None = None,
    include_archived: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> list[Customer]:
    return await party_service.search_parties(
        db,
        Customer,
        user_id,
        query=query,
        include_archived=include_archived,
        limit=limit,
        offset=offset,
    )


async def resolve_customer(
    db: AsyncSession,
    user_id: str,
    query: str,
) -> CustomerResolutionResult:
    status_val, matched, candidates, matched_by = await party_service.resolve_party(
        db, Customer, user_id, query
    )
    return CustomerResolutionResult(
        status=status_val,
        customer=CustomerRead.model_validate(matched) if matched is not None else None,
        candidates=[CustomerRead.model_validate(c) for c in candidates],
        matched_by=matched_by,
    )
