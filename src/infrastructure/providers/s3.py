from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import aioboto3
from botocore.config import Config

from src.core.config import settings


@dataclass
class _S3State:
    session: aioboto3.Session | None = None
    client: Any | None = None
    client_context: Any | None = None


_state = _S3State()


def _has_value(value: str | None) -> bool:
    return value is not None and value != ""


def _get_client_kwargs() -> dict[str, Any]:
    endpoint_url = settings.AWS_S3_ENDPOINT_URL
    has_endpoint = _has_value(endpoint_url)
    addressing_style = "auto" if has_endpoint else "virtual"
    if not has_endpoint and settings.AWS_REGION:
        endpoint_url = f"https://s3.{settings.AWS_REGION}.amazonaws.com"

    kwargs: dict[str, Any] = {
        "config": Config(
            s3={"addressing_style": addressing_style},
            signature_version="s3v4",
        ),
    }
    if _has_value(endpoint_url):
        kwargs["endpoint_url"] = endpoint_url
    if settings.AWS_REGION:
        kwargs["region_name"] = settings.AWS_REGION
    return kwargs


def get_s3_session() -> aioboto3.Session:
    """Returns a cached aioboto3 Session configured with AWS credentials."""
    if _state.session is None:
        session_kwargs: dict[str, Any] = {}
        if _has_value(settings.AWS_ACCESS_KEY_ID):
            session_kwargs["aws_access_key_id"] = settings.AWS_ACCESS_KEY_ID
        if _has_value(settings.AWS_SECRET_ACCESS_KEY):
            session_kwargs["aws_secret_access_key"] = settings.AWS_SECRET_ACCESS_KEY
        if settings.AWS_REGION:
            session_kwargs["region_name"] = settings.AWS_REGION
        _state.session = aioboto3.Session(**session_kwargs)
    return _state.session


async def init_s3_client() -> None:
    """Initializes a shared persistent S3 client for connection pooling."""
    if _state.client is None:
        session = get_s3_session()
        _state.client_context = session.client("s3", **_get_client_kwargs())
        _state.client = await _state.client_context.__aenter__()


async def close_s3_client() -> None:
    """Closes the shared persistent S3 client."""
    if _state.client_context is not None:
        await _state.client_context.__aexit__(None, None, None)
        _state.client_context = None
        _state.client = None


@asynccontextmanager
async def get_s3_client() -> AsyncGenerator[Any, None]:
    """
    Asynchronous context manager providing an active S3 client.
    Uses the pooled persistent client if initialized; otherwise creates a transient client.
    """
    if _state.client is not None:
        yield _state.client
    else:
        session = get_s3_session()
        async with session.client("s3", **_get_client_kwargs()) as client:
            yield client


def get_s3_base_url() -> str:
    """Returns the public base URL for objects stored in S3."""
    if (
        _has_value(settings.AWS_S3_ENDPOINT_URL)
        and settings.AWS_S3_ENDPOINT_URL is not None
    ):
        return (
            f"{settings.AWS_S3_ENDPOINT_URL.rstrip('/')}/{settings.AWS_S3_BUCKET_NAME}"
        )
    return (
        f"https://{settings.AWS_S3_BUCKET_NAME}.s3.{settings.AWS_REGION}.amazonaws.com"
    )
