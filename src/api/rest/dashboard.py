from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.dependencies import get_current_user_id
from src.infrastructure.database import get_db_session
from src.models.dashboard import DashboardSummary
from src.services import dashboard_service

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])


@router.get("")
async def get_dashboard(
    current_user_id: Annotated[str, Depends(get_current_user_id)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    days: Annotated[int, Query(ge=7, le=90)] = 14,
) -> DashboardSummary:
    return await dashboard_service.get_dashboard_summary(
        db,
        current_user_id,
        days=days,
    )
