from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.dependencies import get_current_user_id
from src.core.errors import ValidationFailed
from src.infrastructure.database import get_db_session
from src.models.customer import CustomerResolutionResult
from src.models.ledger_party import EntityResolutionStatus
from src.models.supplier import SupplierResolutionResult
from src.models.voice import (
    VoiceAction,
    VoiceCustomerExtraction,
    VoiceResponse,
    VoiceSupplierExtraction,
)
from src.services import customer_service, supplier_service, voice_service

router = APIRouter(prefix="/voice", tags=["Voice"])

_MAX_VOICE_AUDIO_BYTES = 10 * 1024 * 1024


async def _read_audio_upload(audio: UploadFile) -> tuple[bytes, str]:
    audio_bytes = await audio.read(_MAX_VOICE_AUDIO_BYTES + 1)
    if not audio_bytes:
        raise ValidationFailed("Audio recording is empty.")
    if len(audio_bytes) > _MAX_VOICE_AUDIO_BYTES:
        raise ValidationFailed("Audio recording is too large.")
    return audio_bytes, audio.content_type or "audio/webm"


@router.post("")
async def extract_voice(
    audio: Annotated[UploadFile, File(...)],
    current_user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> VoiceResponse:
    audio_bytes, mime_type = await _read_audio_upload(audio)
    extracted = await voice_service.extract_voice(
        audio_bytes=audio_bytes,
        mime_type=mime_type,
    )

    customer_resolution: CustomerResolutionResult | None = None
    supplier_resolution: SupplierResolutionResult | None = None

    if extracted.action == VoiceAction.CUSTOMER_TRANSACTION:
        if extracted.party_query is not None:
            customer_resolution = await customer_service.resolve_customer(
                db, current_user_id, extracted.party_query
            )
        else:
            customer_resolution = CustomerResolutionResult(
                status=EntityResolutionStatus.NOT_FOUND
            )
    elif extracted.action == VoiceAction.SUPPLIER_TRANSACTION:
        if extracted.party_query is not None:
            supplier_resolution = await supplier_service.resolve_supplier(
                db, current_user_id, extracted.party_query
            )
        else:
            supplier_resolution = SupplierResolutionResult(
                status=EntityResolutionStatus.NOT_FOUND
            )

    return VoiceResponse(
        action=extracted.action,
        party_query=extracted.party_query,
        customer_transaction=extracted.customer_transaction,
        supplier_transaction=extracted.supplier_transaction,
        customer_resolution=customer_resolution,
        supplier_resolution=supplier_resolution,
    )


@router.post("/customers/{customer_id}")
async def extract_customer_voice(
    customer_id: UUID,
    audio: Annotated[UploadFile, File(...)],
    current_user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> VoiceCustomerExtraction:
    customer = await customer_service.get_owned_customer(
        db, current_user_id, customer_id
    )
    audio_bytes, mime_type = await _read_audio_upload(audio)
    return await voice_service.extract_customer_voice(
        audio_bytes=audio_bytes,
        mime_type=mime_type,
        customer_name=customer.name,
    )


@router.post("/suppliers/{supplier_id}")
async def extract_supplier_voice(
    supplier_id: UUID,
    audio: Annotated[UploadFile, File(...)],
    current_user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> VoiceSupplierExtraction:
    supplier = await supplier_service.get_owned_supplier(
        db, current_user_id, supplier_id
    )
    audio_bytes, mime_type = await _read_audio_upload(audio)
    return await voice_service.extract_supplier_voice(
        audio_bytes=audio_bytes,
        mime_type=mime_type,
        supplier_name=supplier.name,
    )
