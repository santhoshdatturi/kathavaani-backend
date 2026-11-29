from fastapi import APIRouter

from src.api.rest.auth import router as auth_router
from src.api.rest.customers import router as customers_router
from src.api.rest.dashboard import router as dashboard_router
from src.api.rest.files import router as files_router
from src.api.rest.me import router as me_router
from src.api.rest.reminders import router as reminders_router
from src.api.rest.suppliers import router as suppliers_router
from src.api.rest.transactions import router as transactions_router
from src.api.rest.voice import router as voice_router
from src.api.rest.webhooks import router as webhooks_router
from src.core.config import settings

api_router = APIRouter(prefix=settings.API_V1_STR)

if settings.ENV in ("development", "local", "test"):
    api_router.include_router(auth_router)

api_router.include_router(me_router)
api_router.include_router(dashboard_router)
api_router.include_router(customers_router)
api_router.include_router(reminders_router)
api_router.include_router(suppliers_router)
api_router.include_router(transactions_router)
api_router.include_router(voice_router)
api_router.include_router(files_router)
api_router.include_router(webhooks_router)
