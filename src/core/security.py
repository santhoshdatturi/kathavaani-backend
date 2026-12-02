import hmac
import json
import logging
from collections.abc import Mapping
from functools import lru_cache
from typing import Any

from clerk_backend_api import Clerk
from clerk_backend_api.security import VerifyTokenOptions, verify_token_async
from clerk_backend_api.security.types import TokenVerificationError
from svix.webhooks import Webhook, WebhookVerificationError

from src.core.config import settings
from src.core.errors import AuthenticationServiceUnavailable

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def get_clerk_client() -> Clerk | None:
    """Returns a cached Clerk Backend API client when CLERK_SECRET_KEY is set."""
    if settings.CLERK_SECRET_KEY:
        return Clerk(bearer_auth=settings.CLERK_SECRET_KEY)
    return None


async def verify_clerk_token(token: str) -> dict[str, Any]:
    """
    Verifies a Clerk session JWT using clerk-backend-api and returns claims.
    Supports mock tokens for automated tests with prefix 'mock-token-' when
    ENV is 'development' or 'test'.
    """
    if token.startswith("mock-token-") and settings.ENV in ("development", "test"):
        uid = token.removeprefix("mock-token-").split("|", 1)[0]
        return {
            "sub": uid,
            "email": f"{uid}@example.com",
            "name": f"User {uid[:8]}",
        }

    if settings.CLERK_SECRET_KEY or settings.CLERK_JWT_KEY:
        options = VerifyTokenOptions(
            secret_key=settings.CLERK_SECRET_KEY or None,
            jwt_key=settings.CLERK_JWT_KEY or None,
            authorized_parties=settings.CLERK_AUTHORIZED_PARTIES or None,
        )
        try:
            return await verify_token_async(token, options)
        except TokenVerificationError as exc:
            logger.warning("Clerk token verification failed: %s", exc.reason)
            raise ValueError(f"Invalid authentication token: {exc.reason}") from exc
        except Exception as exc:
            logger.error("Clerk token verification error: %s", exc)
            raise ValueError(f"Invalid authentication token: {exc}") from exc

    if settings.ENV in ("development", "test"):
        logger.warning(
            "Clerk authentication service used, but CLERK_SECRET_KEY and CLERK_JWT_KEY are not set."
        )
        raise AuthenticationServiceUnavailable()

    logger.error(
        "Clerk authentication service used, but CLERK_SECRET_KEY and CLERK_JWT_KEY are not set."
    )
    raise AuthenticationServiceUnavailable()


async def fetch_clerk_user_profile(clerk_user_id: str) -> dict[str, str | None]:
    """
    Fetches user profile details (email, display_name, avatar_url) from Clerk
    Backend API on first login when session JWT claims omit profile fields.
    """
    clerk = get_clerk_client()
    if clerk is None:
        if not clerk_user_id.startswith("dev-user-"):
            logger.warning(
                "Clerk user profile lookup skipped: CLERK_SECRET_KEY is not set."
            )
        return {}
    if clerk_user_id.startswith("dev-user-"):
        return {}

    try:
        clerk_user = await clerk.users.get_async(user_id=clerk_user_id)
    except Exception as exc:
        logger.warning("Failed to fetch Clerk user %s: %s", clerk_user_id, exc)
        return {}

    email: str | None = None
    if clerk_user.email_addresses:
        primary_id = clerk_user.primary_email_address_id
        for addr in clerk_user.email_addresses:
            if primary_id is not None and addr.id == primary_id:
                email = addr.email_address
                break
        if email is None:
            email = clerk_user.email_addresses[0].email_address

    name_parts = [
        p
        for p in (clerk_user.first_name, clerk_user.last_name)
        if p is not None and p != ""
    ]
    display_name = " ".join(name_parts) or clerk_user.username

    return {
        "email": email,
        "display_name": display_name,
        "avatar_url": clerk_user.image_url,
    }


def verify_clerk_webhook(payload: bytes, headers: Mapping[str, str]) -> dict[str, Any]:
    """
    Verifies a Svix-signed Clerk webhook request and returns the parsed JSON event.
    Raises RuntimeError if signing secret is unconfigured, ValueError on invalid signature.
    """
    secret = settings.CLERK_WEBHOOK_SIGNING_SECRET
    if not secret:
        logger.error(
            "Clerk webhook service used, but CLERK_WEBHOOK_SIGNING_SECRET is not set."
        )
        raise RuntimeError("CLERK_WEBHOOK_SIGNING_SECRET is not set.")

    svix_headers = {
        k.lower(): v
        for k, v in headers.items()
        if k.lower() in ("svix-id", "svix-timestamp", "svix-signature")
    }
    try:
        Webhook(secret).verify(payload, svix_headers)
    except WebhookVerificationError as exc:
        raise ValueError(f"Invalid webhook signature: {exc}") from exc

    data = json.loads(payload.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Invalid webhook payload.")
    return data


def verify_cleanup_webhook(authorization: str | None) -> None:
    """Verifies a Bearer-authenticated scheduled cleanup webhook request."""
    secret = settings.CLEANUP_WEBHOOK_SECRET
    if not secret:
        logger.error(
            "Cleanup webhook service used, but CLEANUP_WEBHOOK_SECRET is not set."
        )
        raise RuntimeError("CLEANUP_WEBHOOK_SECRET is not set.")

    if authorization is None or not authorization.startswith("Bearer "):
        raise ValueError("Missing or invalid cleanup webhook authorization.")

    token = authorization.removeprefix("Bearer ").strip()
    if not token or not hmac.compare_digest(token, secret):
        raise ValueError("Invalid cleanup webhook authorization.")
