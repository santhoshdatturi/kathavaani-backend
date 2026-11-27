from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from src.api.dependencies import get_current_user_id
from src.core.errors import ErrorCode, ValidationFailed
from src.infrastructure.database import get_db_session
from src.models.file import (
    FileDownloadResponse,
    FileUploadRequest,
    FileUploadResponse,
    StoredFile,
    StoredFileRead,
)
from src.services import storage_service

router = APIRouter(prefix="/files", tags=["Files"])


@router.get("")
async def list_files(
    user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    is_active: Annotated[bool | None, Query()] = True,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[StoredFileRead]:
    """Lists uploaded files belonging to the authenticated user."""
    stmt = select(StoredFile).where(col(StoredFile.uploaded_by_id) == user_id)
    if is_active is not None:
        stmt = stmt.where(col(StoredFile.is_active) == is_active)
    stmt = stmt.order_by(col(StoredFile.created_at).desc()).offset(offset).limit(limit)
    files = list((await db.execute(stmt)).scalars().all())
    return [StoredFileRead.model_validate(f) for f in files]


@router.post(
    "/upload-url",
    status_code=status.HTTP_201_CREATED,
)
async def create_upload_url(
    payload: FileUploadRequest,
    user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> FileUploadResponse:
    """Generates a pre-signed S3 PUT URL for direct client upload."""
    if not payload.filename.strip():
        raise ValidationFailed(
            "Filename is required.",
            code=ErrorCode.FILENAME_REQUIRED,
        )

    stored_file, upload_url = await storage_service.create_upload_url(
        db,
        user_id=user_id,
        filename=payload.filename,
        mime_type=payload.mime_type,
        scope=payload.scope,
    )
    return FileUploadResponse(
        file_id=stored_file.id,
        object_key=stored_file.object_key,
        upload_url=upload_url,
    )


@router.get("/{file_id}/download-url")
async def get_download_url(
    file_id: UUID,
    user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> FileDownloadResponse:
    """Generates a pre-signed S3 GET URL for downloading a stored file."""
    download_url = await storage_service.generate_download_url(
        db,
        file_id=file_id,
        user_id=user_id,
    )
    return FileDownloadResponse(file_id=file_id, download_url=download_url)


@router.delete("/{file_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_file(
    file_id: UUID,
    user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> None:
    """Deletes a stored file record and its object in S3."""
    await storage_service.delete_file(
        db,
        file_id=file_id,
        user_id=user_id,
    )
