from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.dependencies import get_token_claims, security
from src.infrastructure.database import get_db_session
from src.models.user import UserPreferencesRead, UserPreferencesUpdate
from src.services import auth_service

router = APIRouter(prefix="/me", tags=["Me"])


@router.get("/preferences")
async def get_my_preferences(
    token_claims: Annotated[dict[str, Any], Depends(get_token_claims)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(security)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> UserPreferencesRead:
    """Return the authenticated shopkeeper's language, onboarding, and recording preferences."""
    clerk_user_id = str(token_claims["sub"])
    is_mock = bool(credentials and credentials.credentials.startswith("mock-token-"))
    user, _ = await auth_service.ensure_user_exists(
        db,
        clerk_user_id,
        claims=token_claims,
        fetch_remote=not is_mock,
    )
    return UserPreferencesRead.model_validate(user)


@router.patch("/preferences")
async def update_my_preferences(
    payload: UserPreferencesUpdate,
    token_claims: Annotated[dict[str, Any], Depends(get_token_claims)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(security)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> UserPreferencesRead:
    """Update the authenticated shopkeeper's language, onboarding, or recording consent."""
    clerk_user_id = str(token_claims["sub"])
    is_mock = bool(credentials and credentials.credentials.startswith("mock-token-"))
    user, _ = await auth_service.ensure_user_exists(
        db,
        clerk_user_id,
        claims=token_claims,
        fetch_remote=not is_mock,
    )

    updates = payload.model_dump(exclude_unset=True)
    if updates:
        for field_name, value in updates.items():
            setattr(user, field_name, value)
        user.updated_at = datetime.now(UTC)
        await db.flush()
        await db.refresh(user)

    return UserPreferencesRead.model_validate(user)
