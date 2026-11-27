import logging
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete as sa_delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from src.core.security import fetch_clerk_user_profile
from src.infrastructure.storage import operations as storage_ops
from src.infrastructure.storage.enums import StorageScope
from src.models.file import StoredFile
from src.models.user import User

logger = logging.getLogger(__name__)


def _extract_clerk_webhook_profile(data: dict[str, Any]) -> dict[str, str | None]:
    email: str | None = None
    email_addresses = data.get("email_addresses") or []
    primary_id = data.get("primary_email_address_id")
    if isinstance(email_addresses, list):
        for entry in email_addresses:
            if not isinstance(entry, dict):
                continue
            addr = entry.get("email_address")
            if primary_id and entry.get("id") == primary_id and addr:
                email = str(addr)
                break
            if email is None and addr:
                email = str(addr)

    first_name = data.get("first_name") or ""
    last_name = data.get("last_name") or ""
    full_name = " ".join(part for part in (first_name, last_name) if part).strip()
    display_name = (
        full_name
        or data.get("username")
        or (email.split("@")[0] if email is not None and "@" in email else "User")
    )
    avatar_url = data.get("image_url") or data.get("profile_image_url")
    return {
        "email": email,
        "display_name": display_name,
        "avatar_url": avatar_url,
    }


async def ensure_user_exists(
    db: AsyncSession,
    clerk_user_id: str,
    *,
    claims: dict[str, Any] | None = None,
    fetch_remote: bool = True,
) -> tuple[User, bool]:
    """
    Returns (User, is_new_user). Creates the User row if missing, safely handling
    concurrent creation races via a savepoint.
    """
    result = await db.execute(select(User).where(col(User.id) == clerk_user_id))
    existing = result.scalar_one_or_none()
    if existing is not None:
        return existing, False

    profile: dict[str, str | None] = {}
    if fetch_remote:
        profile = await fetch_clerk_user_profile(clerk_user_id)

    claims = claims or {}
    email = profile.get("email") or claims.get("email")
    name = (
        profile.get("display_name")
        or claims.get("name")
        or (email.split("@")[0] if isinstance(email, str) and "@" in email else "User")
    )
    avatar_url = (
        profile.get("avatar_url") or claims.get("picture") or claims.get("image_url")
    )
    now = datetime.now(UTC)

    new_user = User(
        id=clerk_user_id,
        email=email,
        display_name=name,
        avatar_url=avatar_url,
        created_at=now,
        updated_at=now,
    )
    try:
        async with db.begin_nested():
            db.add(new_user)
            await db.flush()
    except IntegrityError:
        result = await db.execute(select(User).where(col(User.id) == clerk_user_id))
        concurrent_user = result.scalar_one()
        return concurrent_user, False

    await db.refresh(new_user)
    return new_user, True


async def upsert_user_from_webhook(db: AsyncSession, data: dict[str, Any]) -> None:
    clerk_user_id = data.get("id")
    if not isinstance(clerk_user_id, str) or not clerk_user_id:
        return

    profile = _extract_clerk_webhook_profile(data)
    now = datetime.now(UTC)

    result = await db.execute(select(User).where(col(User.id) == clerk_user_id))
    user = result.scalar_one_or_none()
    if user is None:
        user = User(
            id=clerk_user_id,
            email=profile["email"],
            display_name=profile["display_name"] or "User",
            avatar_url=profile["avatar_url"],
            created_at=now,
            updated_at=now,
        )
        db.add(user)
    else:
        user.email = profile["email"]
        user.display_name = profile["display_name"] or user.display_name
        user.avatar_url = profile["avatar_url"]
        user.updated_at = now
        db.add(user)

    await db.flush()


async def delete_user_from_webhook(db: AsyncSession, clerk_user_id: str) -> None:
    """Cleans up S3 objects, stored file records, and the User record on Clerk deletion."""
    files = list(
        (
            await db.execute(
                select(StoredFile).where(
                    col(StoredFile.uploaded_by_id) == clerk_user_id
                )
            )
        )
        .scalars()
        .all()
    )
    keys_by_scope: dict[StorageScope, list[str]] = defaultdict(list)
    for f in files:
        keys_by_scope[f.storage_scope].append(f.object_key)
    for scope, object_keys in keys_by_scope.items():
        try:
            await storage_ops.delete_many(object_keys=object_keys, scope=scope)
        except Exception:
            logger.exception(
                "Failed to delete S3 objects for deleted user %s scope=%s",
                clerk_user_id,
                scope,
            )

    if files:
        await db.execute(
            sa_delete(StoredFile).where(col(StoredFile.uploaded_by_id) == clerk_user_id)
        )

    await db.execute(sa_delete(User).where(col(User.id) == clerk_user_id))
    await db.flush()


async def handle_clerk_webhook(db: AsyncSession, event: dict[str, Any]) -> str:
    """Processes verified Clerk user lifecycle webhooks."""
    event_type = str(event.get("type") or "")
    data = event.get("data")
    if not isinstance(data, dict):
        return event_type

    if event_type in ("user.created", "user.updated"):
        await upsert_user_from_webhook(db, data)
    elif event_type == "user.deleted":
        clerk_user_id = data.get("id")
        if isinstance(clerk_user_id, str) and clerk_user_id:
            await delete_user_from_webhook(db, clerk_user_id)

    return event_type
