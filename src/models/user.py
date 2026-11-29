import re
from datetime import UTC, datetime

from pydantic import field_validator
from sqlmodel import Field, SQLModel

from src.core.constants import SupportedLanguage

_UPI_ID_PATTERN = re.compile(r"^[a-zA-Z0-9._-]{2,}@[a-zA-Z0-9.-]{2,}$")


class UserPreferencesBase(SQLModel):
    preferred_language: SupportedLanguage = Field(
        default=SupportedLanguage.ENGLISH,
        max_length=20,
        nullable=False,
    )
    onboarding_completed: bool = Field(default=False, nullable=False)
    voice_recording_consent: bool = Field(default=False, nullable=False)
    shop_name: str | None = Field(default=None, max_length=120, nullable=True)
    upi_id: str | None = Field(default=None, max_length=120, nullable=True)


class UserBase(UserPreferencesBase):
    email: str | None = Field(default=None, nullable=True, index=True)
    display_name: str = Field(default="User", min_length=1, max_length=120)
    avatar_url: str | None = Field(default=None, nullable=True)


class User(UserBase, table=True):
    __tablename__ = "users"

    id: str = Field(primary_key=True, index=True)
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC), nullable=False
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC), nullable=False
    )


class UserRead(UserBase):
    id: str
    created_at: datetime
    updated_at: datetime


class UserPreferencesRead(UserPreferencesBase):
    pass


class UserPreferencesUpdate(SQLModel):
    preferred_language: SupportedLanguage | None = None
    onboarding_completed: bool | None = None
    voice_recording_consent: bool | None = None
    shop_name: str | None = Field(default=None, max_length=120)
    upi_id: str | None = Field(default=None, max_length=120)

    @field_validator("shop_name", mode="before")
    @classmethod
    def _clean_shop_name(cls, value: object) -> object:
        if isinstance(value, str):
            cleaned = " ".join(value.strip().split())
            return cleaned or None
        return value

    @field_validator("upi_id", mode="before")
    @classmethod
    def _clean_and_validate_upi_id(cls, value: object) -> object:
        if isinstance(value, str):
            cleaned = value.strip()
            if not cleaned:
                return None
            if not _UPI_ID_PATTERN.match(cleaned):
                msg = "Enter a valid UPI ID (e.g. name@bank)."
                raise ValueError(msg)
            return cleaned
        return value


class SessionResponse(SQLModel):
    user: UserRead
    is_new_user: bool = False
