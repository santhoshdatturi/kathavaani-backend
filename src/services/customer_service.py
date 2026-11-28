import difflib
import re
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import String, cast, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from src.core.errors import CustomerNotFound
from src.models.customer import (
    Customer,
    CustomerCreate,
    CustomerRead,
    CustomerUpdate,
    EntityResolutionResult,
    EntityResolutionStatus,
)
from src.services import storage_service


def _normalize_text(value: str) -> str:
    return " ".join(value.strip().lower().split())


def _digits_only(value: str) -> str:
    return re.sub(r"\D", "", value)


def _clean_optional_str(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _dedupe_aliases(aliases: list[str]) -> list[str]:
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in aliases:
        stripped = " ".join(raw.strip().split())
        key = stripped.lower()
        if stripped and key not in seen:
            seen.add(key)
            cleaned.append(stripped)
    return cleaned


async def get_owned_customer(
    db: AsyncSession,
    user_id: str,
    customer_id: UUID,
    *,
    include_archived: bool = False,
) -> Customer:
    stmt = select(Customer).where(
        col(Customer.id) == customer_id,
        col(Customer.user_id) == user_id,
    )
    if not include_archived:
        stmt = stmt.where(col(Customer.is_archived).is_(False))
    result = await db.execute(stmt)
    customer = result.scalar_one_or_none()
    if customer is None:
        raise CustomerNotFound(str(customer_id))
    return customer


async def create_customer(
    db: AsyncSession,
    user_id: str,
    payload: CustomerCreate,
) -> Customer:
    if payload.photo_file_id is not None:
        await storage_service.activate_owned_file(
            db, file_id=payload.photo_file_id, user_id=user_id
        )
    now = datetime.now(UTC)
    customer = Customer(
        user_id=user_id,
        name=" ".join(payload.name.strip().split()),
        phone=_clean_optional_str(payload.phone),
        notes=_clean_optional_str(payload.notes),
        aliases=_dedupe_aliases(payload.aliases),
        photo_file_id=payload.photo_file_id,
        created_at=now,
        updated_at=now,
    )
    db.add(customer)
    await db.flush()
    await db.refresh(customer)
    return customer


async def update_customer(
    db: AsyncSession,
    user_id: str,
    customer_id: UUID,
    payload: CustomerUpdate,
) -> Customer:
    customer = await get_owned_customer(db, user_id, customer_id)
    if payload.photo_file_id is not None:
        await storage_service.activate_owned_file(
            db, file_id=payload.photo_file_id, user_id=user_id
        )

    updates = payload.model_dump(exclude_unset=True)
    if not updates:
        return customer

    customer.sqlmodel_update(updates)
    if payload.name is not None:
        customer.name = " ".join(payload.name.strip().split())
    if payload.aliases is not None:
        customer.aliases = _dedupe_aliases(payload.aliases)
    customer.updated_at = datetime.now(UTC)
    await db.flush()
    await db.refresh(customer)
    return customer


async def learn_customer_alias(
    db: AsyncSession,
    user_id: str,
    customer_id: UUID,
    alias: str,
) -> Customer:
    customer = await get_owned_customer(db, user_id, customer_id)
    merged = _dedupe_aliases([*customer.aliases, alias])
    if merged != customer.aliases:
        customer.aliases = merged
        customer.updated_at = datetime.now(UTC)
        await db.flush()
        await db.refresh(customer)
    return customer


async def search_customers(
    db: AsyncSession,
    user_id: str,
    *,
    query: str | None = None,
    include_archived: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> list[Customer]:
    stmt = select(Customer).where(col(Customer.user_id) == user_id)
    if not include_archived:
        stmt = stmt.where(col(Customer.is_archived).is_(False))

    if query is not None and query.strip():
        tokens = [tok for tok in _normalize_text(query).split() if tok]
        for tok in tokens:
            pattern = f"%{tok}%"
            stmt = stmt.where(
                or_(
                    col(Customer.name).ilike(pattern),
                    col(Customer.phone).ilike(pattern),
                    cast(col(Customer.aliases), String).ilike(pattern),
                )
            )

    stmt = stmt.order_by(col(Customer.name).asc()).offset(offset).limit(limit)
    result = await db.execute(stmt)
    return list(result.scalars().all())


def _score_customer_candidates(
    candidates: list[Customer],
    normalized_query: str,
) -> EntityResolutionResult:
    query_digits = _digits_only(normalized_query)
    if len(query_digits) >= 6:
        phone_matches = [
            c
            for c in candidates
            if c.phone is not None and _digits_only(c.phone) == query_digits
        ]
        if len(phone_matches) == 1:
            return EntityResolutionResult(
                status=EntityResolutionStatus.MATCHED,
                customer=CustomerRead.model_validate(phone_matches[0]),
                matched_by="phone",
            )
        if len(phone_matches) > 1:
            return EntityResolutionResult(
                status=EntityResolutionStatus.AMBIGUOUS,
                candidates=[CustomerRead.model_validate(c) for c in phone_matches],
                matched_by="phone",
            )

    exact_name_matches = [
        c for c in candidates if _normalize_text(c.name) == normalized_query
    ]
    if len(exact_name_matches) == 1:
        return EntityResolutionResult(
            status=EntityResolutionStatus.MATCHED,
            customer=CustomerRead.model_validate(exact_name_matches[0]),
            matched_by="exact_name",
        )
    if len(exact_name_matches) > 1:
        return EntityResolutionResult(
            status=EntityResolutionStatus.AMBIGUOUS,
            candidates=[CustomerRead.model_validate(c) for c in exact_name_matches],
            matched_by="exact_name",
        )

    exact_alias_matches = [
        c
        for c in candidates
        if any(_normalize_text(alias) == normalized_query for alias in c.aliases)
    ]
    if len(exact_alias_matches) == 1:
        return EntityResolutionResult(
            status=EntityResolutionStatus.MATCHED,
            customer=CustomerRead.model_validate(exact_alias_matches[0]),
            matched_by="alias",
        )
    if len(exact_alias_matches) > 1:
        return EntityResolutionResult(
            status=EntityResolutionStatus.AMBIGUOUS,
            candidates=[CustomerRead.model_validate(c) for c in exact_alias_matches],
            matched_by="alias",
        )

    tokens = [tok for tok in normalized_query.split() if len(tok) >= 2]
    if tokens:
        token_matches: list[Customer] = []
        for c in candidates:
            searchable = " ".join(
                [
                    _normalize_text(c.name),
                    *(_normalize_text(a) for a in c.aliases),
                ]
            )
            if all(tok in searchable for tok in tokens):
                token_matches.append(c)

        if len(token_matches) == 1:
            return EntityResolutionResult(
                status=EntityResolutionStatus.MATCHED,
                customer=CustomerRead.model_validate(token_matches[0]),
                matched_by="tokens",
            )
        if len(token_matches) > 1:
            return EntityResolutionResult(
                status=EntityResolutionStatus.AMBIGUOUS,
                candidates=[CustomerRead.model_validate(c) for c in token_matches],
                matched_by="tokens",
            )

    if len(candidates) == 1:
        return EntityResolutionResult(
            status=EntityResolutionStatus.MATCHED,
            customer=CustomerRead.model_validate(candidates[0]),
            matched_by="substring",
        )

    # If multiple candidates matched a shared first token (e.g. "Ramesh"),
    # use difflib against the full query to resolve minor typos like "Ramesh Redy".
    scored: list[tuple[float, Customer]] = []
    for c in candidates:
        haystacks = [_normalize_text(c.name), *(_normalize_text(a) for a in c.aliases)]
        best = max(
            difflib.SequenceMatcher(None, normalized_query, h).ratio()
            for h in haystacks
        )
        scored.append((best, c))
    scored.sort(key=lambda item: item[0], reverse=True)
    if (
        scored
        and scored[0][0] >= 0.78
        and (len(scored) == 1 or scored[0][0] - scored[1][0] >= 0.12)
    ):
        return EntityResolutionResult(
            status=EntityResolutionStatus.MATCHED,
            customer=CustomerRead.model_validate(scored[0][1]),
            matched_by="fuzzy",
        )

    return EntityResolutionResult(
        status=EntityResolutionStatus.AMBIGUOUS,
        candidates=[CustomerRead.model_validate(c) for c in candidates],
        matched_by="substring",
    )


async def resolve_customer(
    db: AsyncSession,
    user_id: str,
    query: str,
) -> EntityResolutionResult:
    """
    Deterministically resolve a spoken/text customer reference to a unique Customer ID.
    Never invents IDs; returns AMBIGUOUS with candidates when multiple profiles match.
    """
    normalized_query = _normalize_text(query)
    if not normalized_query:
        return EntityResolutionResult(status=EntityResolutionStatus.NOT_FOUND)

    # 1. SQL ILIKE pre-filter across name, phone, and aliases
    tokens = [tok for tok in normalized_query.split() if len(tok) >= 2] or [
        normalized_query
    ]
    token_filters = []
    for tok in tokens:
        pattern = f"%{tok}%"
        token_filters.append(
            or_(
                col(Customer.name).ilike(pattern),
                col(Customer.phone).ilike(pattern),
                cast(col(Customer.aliases), String).ilike(pattern),
            )
        )

    stmt = (
        select(Customer)
        .where(
            col(Customer.user_id) == user_id,
            col(Customer.is_archived).is_(False),
            or_(*token_filters),
        )
        .order_by(col(Customer.name).asc())
        .limit(25)
    )
    sql_result = await db.execute(stmt)
    candidates = list(sql_result.scalars().all())

    if candidates:
        return _score_customer_candidates(candidates, normalized_query)

    # 2. Lightweight difflib typo fallback only when SQL ILIKE returned 0 rows
    proj_result = await db.execute(
        select(
            col(Customer.id),
            col(Customer.name),
            col(Customer.aliases),
        ).where(
            col(Customer.user_id) == user_id,
            col(Customer.is_archived).is_(False),
        )
    )
    fuzzy_ids: list[UUID] = []
    for cid, name, aliases in proj_result.all():
        haystacks = [
            _normalize_text(name),
            *(_normalize_text(a) for a in (aliases or [])),
        ]
        best_ratio = max(
            difflib.SequenceMatcher(None, normalized_query, h).ratio()
            for h in haystacks
        )
        if best_ratio >= 0.72:
            fuzzy_ids.append(cid)

    if not fuzzy_ids:
        return EntityResolutionResult(status=EntityResolutionStatus.NOT_FOUND)

    full_result = await db.execute(
        select(Customer).where(
            col(Customer.user_id) == user_id,
            col(Customer.id).in_(fuzzy_ids),
        )
    )
    fuzzy_customers = list(full_result.scalars().all())
    if len(fuzzy_customers) == 1:
        return EntityResolutionResult(
            status=EntityResolutionStatus.MATCHED,
            customer=CustomerRead.model_validate(fuzzy_customers[0]),
            matched_by="fuzzy",
        )
    return EntityResolutionResult(
        status=EntityResolutionStatus.AMBIGUOUS,
        candidates=[CustomerRead.model_validate(c) for c in fuzzy_customers],
        matched_by="fuzzy",
    )
