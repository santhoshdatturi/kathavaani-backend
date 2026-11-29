import json
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.dependencies import get_current_user_id
from src.core.errors import ValidationFailed
from src.infrastructure.database import get_db_session
from src.models.ledger_party import PartyKind
from src.models.voice import (
    VoiceCustomerExtraction,
    VoicePartyExtraction,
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
    return await voice_service.extract_voice(
        db=db,
        user_id=current_user_id,
        audio_bytes=audio_bytes,
        mime_type=mime_type,
    )


@router.post("/party")
async def extract_party_voice(
    audio: Annotated[UploadFile, File(...)],
    current_user_id: Annotated[str, Depends(get_current_user_id)],
    party_kind: Annotated[PartyKind, Query()] = PartyKind.CUSTOMER,
    current_name: Annotated[str | None, Form()] = None,
    current_phone: Annotated[str | None, Form()] = None,
    current_aliases: Annotated[str | None, Form()] = None,
) -> VoicePartyExtraction:
    del current_user_id
    parsed_aliases: list[str] = []
    if current_aliases is not None:
        try:
            loaded = json.loads(current_aliases)
            if isinstance(loaded, list):
                parsed_aliases = [str(item) for item in loaded]
        except json.JSONDecodeError:
            parsed_aliases = [
                part.strip() for part in current_aliases.split(",") if part.strip()
            ]
    audio_bytes, mime_type = await _read_audio_upload(audio)
    return await voice_service.extract_party_details_voice(
        audio_bytes=audio_bytes,
        mime_type=mime_type,
        party_kind=party_kind,
        current_name=current_name,
        current_phone=current_phone,
        current_aliases=parsed_aliases,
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
        db=db,
        user_id=current_user_id,
        customer=customer,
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
