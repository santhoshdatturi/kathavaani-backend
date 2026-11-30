import asyncio
from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass

from google import genai
from google.genai import types as genai_types
from pydantic import BaseModel

from src.core.config import settings

_RETRY_OPTIONS = genai_types.HttpRetryOptions(
    attempts=2,
    initial_delay=0.5,
    max_delay=2.0,
)


@dataclass
class _GeminiState:
    client: genai.Client | None = None
    api_key: str = ""
    timeout_seconds: float = 0.0


_state = _GeminiState()


def _build_client(api_key: str, timeout_seconds: float) -> genai.Client:
    # Using native async `client.aio` avoids blocking asyncio.to_thread worker
    # threads on shutdown and uses aiohttp's Happy Eyeballs (RFC 8305) so broken
    # IPv6 routes fail over to IPv4 in ~250ms instead of stalling sequentially.
    timeout_ms = max(1000, int(timeout_seconds * 1000))
    return genai.Client(
        api_key=api_key,
        http_options=genai_types.HttpOptions(
            timeout=timeout_ms,
            retry_options=_RETRY_OPTIONS,
        ),
    )


async def init_gemini_client() -> None:
    """Initializes a shared persistent Gemini client for connection reuse."""
    if settings.GEMINI_API_KEY and _state.client is None:
        _state.api_key = settings.GEMINI_API_KEY
        _state.timeout_seconds = settings.GEMINI_TIMEOUT_SECONDS
        _state.client = _build_client(_state.api_key, _state.timeout_seconds)


async def close_gemini_client() -> None:
    """Closes the shared persistent Gemini client cleanly on shutdown."""
    client = _state.client
    _state.client = None
    _state.api_key = ""
    _state.timeout_seconds = 0.0
    if client is not None:
        try:
            await client.aio.aclose()
        finally:
            client.close()


@asynccontextmanager
async def get_gemini_client(api_key: str) -> AsyncGenerator[genai.Client, None]:
    """Yields the pooled Gemini client when matching active config, else a transient one."""
    if (
        _state.client is not None
        and _state.api_key == api_key
        and _state.timeout_seconds == settings.GEMINI_TIMEOUT_SECONDS
    ):
        yield _state.client
        return

    client = _build_client(api_key, settings.GEMINI_TIMEOUT_SECONDS)
    try:
        yield client
    finally:
        try:
            await client.aio.aclose()
        finally:
            client.close()


async def generate_structured[TModel: BaseModel](
    *,
    api_key: str,
    contents: Sequence[str | genai_types.Part],
    response_schema: type[TModel],
    temperature: float = 0.0,
) -> TModel:
    """Calls Gemini async API with bounded timeout and returns a validated schema."""
    content_list: list[str | genai_types.Part] = list(contents)
    async with get_gemini_client(api_key) as client:
        response = await asyncio.wait_for(
            client.aio.models.generate_content(
                model=settings.GEMINI_MODEL,
                contents=content_list,
                config=genai_types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=response_schema,
                    temperature=temperature,
                ),
            ),
            timeout=settings.GEMINI_TIMEOUT_SECONDS,
        )

    raw_text = (response.text or "").strip()
    if not raw_text:
        return response_schema()
    return response_schema.model_validate_json(raw_text)
