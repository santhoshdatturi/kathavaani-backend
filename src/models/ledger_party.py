from enum import StrEnum
from uuid import UUID

from sqlalchemy import JSON
from sqlmodel import Field, SQLModel


class EntityResolutionStatus(StrEnum):
    MATCHED = "matched"
    AMBIGUOUS = "ambiguous"
    NOT_FOUND = "not_found"


class PartyBase(SQLModel):
    name: str = Field(min_length=1, max_length=120, index=True)
    phone: str | None = Field(default=None, max_length=20, index=True)
    notes: str | None = Field(default=None, max_length=500)
    aliases: list[str] = Field(
        default_factory=list,
        sa_type=JSON,
        nullable=False,
    )
    photo_file_id: UUID | None = Field(
        default=None,
        foreign_key="stored_files.id",
        nullable=True,
    )


class PartyUpdate(SQLModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    phone: str | None = Field(default=None, max_length=20)
    notes: str | None = Field(default=None, max_length=500)
    aliases: list[str] | None = None
    photo_file_id: UUID | None = None


class PartyAliasCreate(SQLModel):
    alias: str = Field(min_length=1, max_length=120)


class EntityResolutionRequest(SQLModel):
    query: str = Field(min_length=1, max_length=200)
