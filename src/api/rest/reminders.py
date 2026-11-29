from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.dependencies import get_current_user_id
from src.infrastructure.database import get_db_session
from src.models.voice import VoiceReminderPayload
from src.services import reminder_service
from src.services.reminder_service import ReminderDraftRequest

router = APIRouter(prefix="/reminders", tags=["Reminders"])


@router.post("/draft")
async def draft_payment_reminders(
    payload: ReminderDraftRequest,
    current_user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> VoiceReminderPayload:
    return await reminder_service.draft_reminders_for_ids(
        db,
        current_user_id,
        customer_ids=payload.customer_ids,
        tone=payload.tone,
        amount_mode=payload.amount_mode,
        requested_amount=payload.requested_amount,
        language=payload.language,
    )
