from datetime import UTC, datetime

from sqlmodel import Field, SQLModel

from src.core.constants import SupportedLanguage


class UserPreferencesBase(SQLModel):
    preferred_language: SupportedLanguage = Field(
        default=SupportedLanguage.ENGLISH,
        max_length=20,
        nullable=False,
    )
    onboarding_completed: bool = Field(default=False, nullable=False)
    voice_recording_consent: bool = Field(default=False, nullable=False)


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


class SessionResponse(SQLModel):
    user: UserRead
    is_new_user: bool = False
