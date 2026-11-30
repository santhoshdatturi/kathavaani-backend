from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any, cast

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.api.error_handlers import register_error_handlers
from src.api.router import api_router
from src.core.config import settings
from src.infrastructure.database import log_database_status
from src.infrastructure.providers.gemini import close_gemini_client, init_gemini_client
from src.infrastructure.providers.s3 import close_s3_client, init_s3_client


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
    log_database_status()
    await init_s3_client()
    await init_gemini_client()
    try:
        yield
    finally:
        await close_gemini_client()
        await close_s3_client()


def create_app() -> FastAPI:
    application = FastAPI(
        title="Kathavaani API",
        description="Kathavaani backend API",
        version="0.1.0",
        docs_url="/docs",
        redoc_url="/redoc",
        lifespan=lifespan,
    )

    register_error_handlers(application)

    application.add_middleware(
        cast(Any, CORSMiddleware),
        allow_origins=settings.CORS_ORIGINS,
        allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.get("/health", tags=["Health"])
    async def health_check() -> dict[str, str]:
        return {"status": "ok", "env": settings.ENV}

    @application.get("/", tags=["Health"])
    async def root() -> dict[str, str]:
        return {"status": "ok", "service": "Kathavaani API"}

    application.include_router(api_router)
    return application


app = create_app()
