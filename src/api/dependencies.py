from typing import Annotated, Any

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.errors import AuthenticationRequired, InvalidAuthenticationToken
from src.core.security import verify_clerk_token
from src.infrastructure.database import get_db_session

DbSession = Annotated[AsyncSession, Depends(get_db_session)]

security = HTTPBearer(auto_error=False)


async def get_token_claims(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(security)],
) -> dict[str, Any]:
    """Statelessly verifies the Clerk Bearer JWT and returns its claims."""
    if not credentials or not credentials.credentials:
        raise AuthenticationRequired()

    try:
        token_claims = await verify_clerk_token(credentials.credentials)
    except ValueError as exc:
        raise InvalidAuthenticationToken() from exc

    if not token_claims.get("sub"):
        raise InvalidAuthenticationToken()

    return token_claims


async def get_current_user_id(
    token_claims: Annotated[dict[str, Any], Depends(get_token_claims)],
) -> str:
    """Returns the Clerk user ID (`sub`) directly from the verified JWT without a DB query."""
    return str(token_claims["sub"])
