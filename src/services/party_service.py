import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from rapidfuzz import fuzz
from sqlalchemy import String, cast, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from src.core.errors import NotFoundError
from src.models.customer import Customer
from src.models.ledger_party import EntityResolutionStatus, PartyBase, PartyUpdate
from src.models.supplier import Supplier
from src.services import storage_service


@dataclass(frozen=True, slots=True)
class ScoredParty[TParty: Customer | Supplier]:
    party: TParty
    score: float
    matched_by: str


def _normalize_text(value: str) -> str:
    return " ".join(value.strip().lower().split())


def _digits_only(value: str) -> str:
    return re.sub(r"\D", "", value)


def _fuzzy_score(normalized_query: str, name: str, aliases: list[str]) -> float:
    """Return the best RapidFuzz similarity score (0-100) across name and aliases."""
    haystacks = [_normalize_text(name), *(_normalize_text(a) for a in aliases)]
    best = 0.0
    use_partial = len(normalized_query) >= 4
    for h in haystacks:
        if not h:
            continue
        score = fuzz.WRatio(normalized_query, h)
        if use_partial:
            score = max(score, fuzz.partial_ratio(normalized_query, h))
        best = max(best, score)
    return best


def _best_fuzzy_score(queries: Sequence[str], name: str, aliases: list[str]) -> float:
    return max((_fuzzy_score(q, name, aliases) for q in queries), default=0.0)


async def _fuzzy_rank_parties[TParty: Customer | Supplier](
    db: AsyncSession,
    model: type[TParty],
    user_id: str,
    queries: Sequence[str],
    *,
    include_archived: bool = False,
    min_score: float = 78.0,
    limit: int = 5,
) -> list[tuple[float, TParty]]:
    """Score (id, name, aliases) in memory with RapidFuzz and fetch the top matching rows."""
    proj_stmt = select(col(model.id), col(model.name), col(model.aliases)).where(
        col(model.user_id) == user_id
    )
    if not include_archived:
        proj_stmt = proj_stmt.where(col(model.is_archived).is_(False))

    proj_result = await db.execute(proj_stmt)
    scored_ids: list[tuple[float, UUID]] = []
    for pid, name, aliases in proj_result.all():
        score = _best_fuzzy_score(queries, name, aliases or [])
        if score >= min_score:
            scored_ids.append((score, pid))

    if not scored_ids:
        return []

    scored_ids.sort(key=lambda item: item[0], reverse=True)
    top_scored = scored_ids[:limit]
    top_ids = [pid for _, pid in top_scored]

    full_result = await db.execute(
        select(model).where(
            col(model.user_id) == user_id,
            col(model.id).in_(top_ids),
        )
    )
    by_id = {row.id: row for row in full_result.scalars().all()}
    return [(score, by_id[pid]) for score, pid in top_scored if pid in by_id]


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
        aliases=_dedupe_aliases(payload.aliases),
        photo_file_id=payload.photo_file_id,
        last_txn_at=now,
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


async def list_parties[TParty: Customer | Supplier](
    db: AsyncSession,
    model: type[TParty],
    user_id: str,
    *,
    include_archived: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> list[TParty]:
    stmt = select(model).where(col(model.user_id) == user_id)
    if not include_archived:
        stmt = stmt.where(col(model.is_archived).is_(False))

    stmt = (
        stmt.order_by(col(model.last_txn_at).desc(), col(model.name).asc())
        .offset(offset)
        .limit(limit)
    )
    result = await db.execute(stmt)
    return list(result.scalars().all())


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
    rows = list(result.scalars().all())
    if rows or query is None or not query.strip() or offset > 0:
        return rows

    ranked = await _fuzzy_rank_parties(
        db,
        model,
        user_id,
        [_normalize_text(query)],
        include_archived=include_archived,
        min_score=75.0,
        limit=min(limit, 10),
    )
    return [party for _, party in ranked]


def _match_exact_or_tokens[TParty: Customer | Supplier](
    candidates: list[TParty],
    queries: Sequence[str],
) -> list[ScoredParty[TParty]]:
    for normalized_query in queries:
        query_digits = _digits_only(normalized_query)
        if len(query_digits) >= 6:
            phone_matches = [
                c
                for c in candidates
                if c.phone is not None and _digits_only(c.phone) == query_digits
            ]
            if phone_matches:
                return [
                    ScoredParty(party=c, score=100.0, matched_by="phone")
                    for c in phone_matches[:5]
                ]

        exact_name_matches = [
            c for c in candidates if _normalize_text(c.name) == normalized_query
        ]
        if exact_name_matches:
            return [
                ScoredParty(party=c, score=100.0, matched_by="exact_name")
                for c in exact_name_matches[:5]
            ]

        exact_alias_matches = [
            c
            for c in candidates
            if any(_normalize_text(alias) == normalized_query for alias in c.aliases)
        ]
        if exact_alias_matches:
            return [
                ScoredParty(party=c, score=100.0, matched_by="alias")
                for c in exact_alias_matches[:5]
            ]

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
                return [
                    ScoredParty(
                        party=token_matches[0], score=100.0, matched_by="tokens"
                    )
                ]

    return []


async def rank_party_candidates[TParty: Customer | Supplier](
    db: AsyncSession,
    model: type[TParty],
    user_id: str,
    raw_queries: Sequence[str],
    *,
    min_score: float = 45.0,
    limit: int = 10,
) -> list[ScoredParty[TParty]]:
    """Query DB and score active parties with RapidFuzz across all queries/variants."""
    queries: list[str] = []
    seen_q: set[str] = set()
    for raw in raw_queries:
        norm = _normalize_text(raw)
        if norm and norm not in seen_q:
            seen_q.add(norm)
            queries.append(norm)

    if not queries:
        return []

    token_filters = []
    seen_tokens: set[str] = set()
    for q in queries:
        q_tokens = [tok for tok in q.split() if len(tok) >= 2] or [q]
        for tok in q_tokens:
            if tok in seen_tokens:
                continue
            seen_tokens.add(tok)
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
        .limit(50)
    )
    sql_candidates = list((await db.execute(stmt)).scalars().all())
    if sql_candidates:
        exact_hits = _match_exact_or_tokens(sql_candidates, queries)
        if exact_hits:
            return exact_hits

    ranked = await _fuzzy_rank_parties(
        db,
        model,
        user_id,
        queries,
        min_score=min_score,
        limit=limit,
    )
    return [
        ScoredParty(party=party, score=score, matched_by="fuzzy")
        for score, party in ranked
    ]


async def resolve_party[TParty: Customer | Supplier](
    db: AsyncSession,
    model: type[TParty],
    user_id: str,
    query: str,
) -> tuple[EntityResolutionStatus, TParty | None, list[TParty], str | None]:
    """
    Deterministically resolve a customer or supplier reference using DB + RapidFuzz.
    Returns (status, matched_party, candidates, matched_by).
    """
    scored = await rank_party_candidates(
        db,
        model,
        user_id,
        [query],
        min_score=78.0,
        limit=5,
    )
    if not scored:
        return EntityResolutionStatus.NOT_FOUND, None, [], None

    strong = [item for item in scored if item.score >= 85.0]
    if len(strong) == 1:
        return (
            EntityResolutionStatus.MATCHED,
            strong[0].party,
            [],
            strong[0].matched_by,
        )
    if len(strong) > 1:
        return (
            EntityResolutionStatus.AMBIGUOUS,
            None,
            [item.party for item in strong[:5]],
            strong[0].matched_by,
        )

    if len(scored) == 1:
        return (
            EntityResolutionStatus.MATCHED,
            scored[0].party,
            [],
            scored[0].matched_by,
        )
    return (
        EntityResolutionStatus.AMBIGUOUS,
        None,
        [item.party for item in scored[:5]],
        scored[0].matched_by,
    )
