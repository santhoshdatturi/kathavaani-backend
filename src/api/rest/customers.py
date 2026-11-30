from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.dependencies import get_current_user_id
from src.infrastructure.database import get_db_session
from src.models.customer import (
    CustomerCreate,
    CustomerRead,
    CustomerResolutionResult,
    CustomerUpdate,
)
from src.models.ledger_party import EntityResolutionRequest, PartyAliasCreate
from src.services import auth_service, customer_service

router = APIRouter(prefix="/customers", tags=["Customers"])


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_customer(
    payload: CustomerCreate,
    current_user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> CustomerRead:
    await auth_service.ensure_user_exists(db, current_user_id, fetch_remote=False)
    customer = await customer_service.create_customer(db, current_user_id, payload)
    return CustomerRead.model_validate(customer)


@router.get("")
async def list_customers(
    current_user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    include_archived: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[CustomerRead]:
    customers = await customer_service.list_customers(
        db,
        current_user_id,
        include_archived=include_archived,
        limit=limit,
        offset=offset,
    )
    return [CustomerRead.model_validate(c) for c in customers]


@router.get("/search")
async def search_customers(
    query: Annotated[str, Query(min_length=1, max_length=120)],
    current_user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    include_archived: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[CustomerRead]:
    customers = await customer_service.search_customers(
        db,
        current_user_id,
        query=query,
        include_archived=include_archived,
        limit=limit,
        offset=offset,
    )
    return [CustomerRead.model_validate(c) for c in customers]


@router.post("/resolve")
async def resolve_customer(
    payload: EntityResolutionRequest,
    current_user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> CustomerResolutionResult:
    return await customer_service.resolve_customer(
        db,
        current_user_id,
        payload.query,
    )


@router.get("/{customer_id}")
async def get_customer(
    customer_id: UUID,
    current_user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> CustomerRead:
    customer = await customer_service.get_owned_customer(
        db, current_user_id, customer_id, include_archived=True
    )
    return CustomerRead.model_validate(customer)


@router.patch("/{customer_id}")
async def update_customer(
    customer_id: UUID,
    payload: CustomerUpdate,
    current_user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> CustomerRead:
    customer = await customer_service.update_customer(
        db, current_user_id, customer_id, payload
    )
    return CustomerRead.model_validate(customer)


@router.post("/{customer_id}/aliases")
async def add_customer_alias(
    customer_id: UUID,
    payload: PartyAliasCreate,
    current_user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> CustomerRead:
    customer = await customer_service.learn_customer_alias(
        db, current_user_id, customer_id, payload.alias
    )
    return CustomerRead.model_validate(customer)


@router.delete("/{customer_id}", status_code=status.HTTP_204_NO_CONTENT)
async def archive_customer(
    customer_id: UUID,
    current_user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    customer = await customer_service.get_owned_customer(
        db, current_user_id, customer_id
    )
    customer.is_archived = True
    customer.updated_at = datetime.now(UTC)
    await db.flush()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
