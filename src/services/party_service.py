import difflib
import re
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import String, cast, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from src.core.errors import NotFoundError
from src.models.customer import Customer
from src.models.ledger_party import EntityResolutionStatus, PartyBase, PartyUpdate
from src.models.supplier import Supplier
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


async def get_owned_party[TParty: Customer | Supplier](
    db: AsyncSession,
    model: type[TParty],
    user_id: str,
    party_id: UUID,
    *,
    not_found_exc: type[NotFoundError],
    include_archived: bool = False,
) -> TParty:
    stmt = select(model).where(
        col(model.id) == party_id,
        col(model.user_id) == user_id,
    )
    if not include_archived:
        stmt = stmt.where(col(model.is_archived).is_(False))
    result = await db.execute(stmt)
    party = result.scalar_one_or_none()
    if party is None:
        raise not_found_exc(str(party_id))
    return party


async def create_party[TParty: Customer | Supplier](
    db: AsyncSession,
    model: type[TParty],
    user_id: str,
    payload: PartyBase,
) -> TParty:
    if payload.photo_file_id is not None:
        await storage_service.activate_owned_file(
            db, file_id=payload.photo_file_id, user_id=user_id
        )
    now = datetime.now(UTC)
    party = model(
        user_id=user_id,
        name=" ".join(payload.name.strip().split()),
        phone=_clean_optional_str(payload.phone),
        notes=_clean_optional_str(payload.notes),
        aliases=_dedupe_aliases(payload.aliases),
        photo_file_id=payload.photo_file_id,
        created_at=now,
        updated_at=now,
    )
    db.add(party)
    await db.flush()
    await db.refresh(party)
    return party


async def update_party[TParty: Customer | Supplier](
    db: AsyncSession,
    model: type[TParty],
    user_id: str,
    party_id: UUID,
    payload: PartyUpdate,
    *,
    not_found_exc: type[NotFoundError],
) -> TParty:
    party = await get_owned_party(
        db, model, user_id, party_id, not_found_exc=not_found_exc
    )
    if payload.photo_file_id is not None:
        await storage_service.activate_owned_file(
            db, file_id=payload.photo_file_id, user_id=user_id
        )

    updates = payload.model_dump(exclude_unset=True)
    if not updates:
        return party

    party.sqlmodel_update(updates)
    if payload.name is not None:
        party.name = " ".join(payload.name.strip().split())
    if payload.aliases is not None:
        party.aliases = _dedupe_aliases(payload.aliases)
    party.updated_at = datetime.now(UTC)
    await db.flush()
    await db.refresh(party)
    return party


async def learn_party_alias[TParty: Customer | Supplier](
    db: AsyncSession,
    model: type[TParty],
    user_id: str,
    party_id: UUID,
    alias: str,
    *,
    not_found_exc: type[NotFoundError],
) -> TParty:
    party = await get_owned_party(
        db, model, user_id, party_id, not_found_exc=not_found_exc
    )
    merged = _dedupe_aliases([*party.aliases, alias])
    if merged != party.aliases:
        party.aliases = merged
        party.updated_at = datetime.now(UTC)
        await db.flush()
        await db.refresh(party)
    return party


async def search_parties[TParty: Customer | Supplier](
    db: AsyncSession,
    model: type[TParty],
    user_id: str,
    *,
    query: str | None = None,
    include_archived: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> list[TParty]:
    stmt = select(model).where(col(model.user_id) == user_id)
    if not include_archived:
        stmt = stmt.where(col(model.is_archived).is_(False))

    if query is not None and query.strip():
        tokens = [tok for tok in _normalize_text(query).split() if tok]
        for tok in tokens:
            pattern = f"%{tok}%"
            stmt = stmt.where(
                or_(
                    col(model.name).ilike(pattern),
                    col(model.phone).ilike(pattern),
                    cast(col(model.aliases), String).ilike(pattern),
                )
            )

    stmt = stmt.order_by(col(model.name).asc()).offset(offset).limit(limit)
    result = await db.execute(stmt)
    return list(result.scalars().all())


def _score_candidates[TParty: Customer | Supplier](
    candidates: list[TParty],
    normalized_query: str,
) -> tuple[EntityResolutionStatus, TParty | None, list[TParty], str | None]:
    query_digits = _digits_only(normalized_query)
    if len(query_digits) >= 6:
        phone_matches = [
            c
            for c in candidates
            if c.phone is not None and _digits_only(c.phone) == query_digits
        ]
        if len(phone_matches) == 1:
            return EntityResolutionStatus.MATCHED, phone_matches[0], [], "phone"
        if len(phone_matches) > 1:
            return EntityResolutionStatus.AMBIGUOUS, None, phone_matches, "phone"

    exact_name_matches = [
        c for c in candidates if _normalize_text(c.name) == normalized_query
    ]
    if len(exact_name_matches) == 1:
        return (
            EntityResolutionStatus.MATCHED,
            exact_name_matches[0],
            [],
            "exact_name",
        )
    if len(exact_name_matches) > 1:
        return (
            EntityResolutionStatus.AMBIGUOUS,
            None,
            exact_name_matches,
            "exact_name",
        )

    exact_alias_matches = [
        c
        for c in candidates
        if any(_normalize_text(alias) == normalized_query for alias in c.aliases)
    ]
    if len(exact_alias_matches) == 1:
        return EntityResolutionStatus.MATCHED, exact_alias_matches[0], [], "alias"
    if len(exact_alias_matches) > 1:
        return EntityResolutionStatus.AMBIGUOUS, None, exact_alias_matches, "alias"

    tokens = [tok for tok in normalized_query.split() if len(tok) >= 2]
    if tokens:
        token_matches: list[TParty] = []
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
            return EntityResolutionStatus.MATCHED, token_matches[0], [], "tokens"
        if len(token_matches) > 1:
            return EntityResolutionStatus.AMBIGUOUS, None, token_matches, "tokens"

    if len(candidates) == 1:
        return EntityResolutionStatus.MATCHED, candidates[0], [], "substring"

    scored: list[tuple[float, TParty]] = []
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
        return EntityResolutionStatus.MATCHED, scored[0][1], [], "fuzzy"

    return EntityResolutionStatus.AMBIGUOUS, None, candidates, "substring"


async def resolve_party[TParty: Customer | Supplier](
    db: AsyncSession,
    model: type[TParty],
    user_id: str,
    query: str,
) -> tuple[EntityResolutionStatus, TParty | None, list[TParty], str | None]:
    """
    Deterministically resolve a spoken/text customer or supplier reference.
    Returns (status, matched_party, candidates, matched_by).
    """
    normalized_query = _normalize_text(query)
    if not normalized_query:
        return EntityResolutionStatus.NOT_FOUND, None, [], None

    tokens = [tok for tok in normalized_query.split() if len(tok) >= 2] or [
        normalized_query
    ]
    token_filters = []
    for tok in tokens:
        pattern = f"%{tok}%"
        token_filters.append(
            or_(
                col(model.name).ilike(pattern),
                col(model.phone).ilike(pattern),
                cast(col(model.aliases), String).ilike(pattern),
            )
        )

    stmt = (
        select(model)
        .where(
            col(model.user_id) == user_id,
            col(model.is_archived).is_(False),
            or_(*token_filters),
        )
        .order_by(col(model.name).asc())
        .limit(25)
    )
    candidates = list((await db.execute(stmt)).scalars().all())

    if candidates:
        return _score_candidates(candidates, normalized_query)

    proj_result = await db.execute(
        select(col(model.id), col(model.name), col(model.aliases)).where(
            col(model.user_id) == user_id,
            col(model.is_archived).is_(False),
        )
    )
    fuzzy_ids: list[UUID] = []
    for pid, name, aliases in proj_result.all():
        haystacks = [
            _normalize_text(name),
            *(_normalize_text(a) for a in (aliases or [])),
        ]
        best_ratio = max(
            difflib.SequenceMatcher(None, normalized_query, h).ratio()
            for h in haystacks
        )
        if best_ratio >= 0.72:
            fuzzy_ids.append(pid)

    if not fuzzy_ids:
        return EntityResolutionStatus.NOT_FOUND, None, [], None

    full_result = await db.execute(
        select(model).where(
            col(model.user_id) == user_id,
            col(model.id).in_(fuzzy_ids),
        )
    )
    fuzzy_matches = list(full_result.scalars().all())
    if len(fuzzy_matches) == 1:
        return EntityResolutionStatus.MATCHED, fuzzy_matches[0], [], "fuzzy"
    return EntityResolutionStatus.AMBIGUOUS, None, fuzzy_matches, "fuzzy"
