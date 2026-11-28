import asyncio
import logging
from decimal import Decimal

from google import genai
from google.genai import types as genai_types
from pydantic import BaseModel

from src.core.config import settings
from src.core.errors import DependencyUnavailable, ErrorCode, ExternalServiceFailed
from src.models.voice import (
    VoiceCustomerExtraction,
    VoiceExtraction,
    VoiceTransactionData,
)

logger = logging.getLogger(__name__)

_TRANSACTION_RULE = (
    "The shopkeeper may speak in Telugu, Hindi, Tamil, Kannada, Malayalam, Bengali, "
    "Marathi, Gujarati, Punjabi, Odia, Assamese, Urdu, English, or mixed-language speech.\n"
    "Determine:\n"
    "- action: 'transaction' if the shopkeeper is recording a credit or payment; "
    "'unknown' if the audio is unrelated or completely unintelligible.\n"
    "- transaction (when action is 'transaction'):\n"
    "  - type: 'credit_given' when adding credit/dues to the customer's account "
    "(e.g. 'add 200', '200 add cheyyi', '200 likh do', '200 udhar'); "
    "'payment_received' when the customer paid money "
    "(e.g. 'paid 100', '100 ichadu', '100 diya', 'received 100'). Return null if unclear.\n"
    "  - amount: the positive numeric rupee amount as a decimal number (e.g. 200 or 12.50). "
    "Return null if no clear positive amount is spoken.\n"
    "Never guess or invent an amount or transaction type when the audio is unclear."
)


def _ensure_gemini_configured() -> str:
    if not settings.GEMINI_API_KEY:
        logger.warning(
            "Gemini voice service used, but required setting GEMINI_API_KEY is not set."
        )
        raise DependencyUnavailable(
            "Voice analysis service is temporarily unavailable.",
            code=ErrorCode.DEPENDENCY_UNAVAILABLE,
        )
    return settings.GEMINI_API_KEY


def _generate_structured_sync[TModel: BaseModel](
    *,
    api_key: str,
    audio_bytes: bytes,
    mime_type: str,
    prompt: str,
    response_schema: type[TModel],
) -> TModel:
    with genai.Client(api_key=api_key) as client:
        response = client.models.generate_content(
            model=settings.GEMINI_MODEL,
            contents=[
                genai_types.Part.from_bytes(
                    data=audio_bytes,
                    mime_type=mime_type or "audio/webm",
                ),
                prompt,
            ],
            config=genai_types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=response_schema,
                temperature=0.0,
            ),
        )

    raw_text = (response.text or "").strip()
    if not raw_text:
        return response_schema()
    return response_schema.model_validate_json(raw_text)


async def generate_structured_from_audio[TModel: BaseModel](
    *,
    audio_bytes: bytes,
    mime_type: str,
    prompt: str,
    response_schema: type[TModel],
) -> TModel:
    """Generic Gemini multimodal helper returning a validated structured output."""
    api_key = _ensure_gemini_configured()
    try:
        return await asyncio.to_thread(
            _generate_structured_sync,
            api_key=api_key,
            audio_bytes=audio_bytes,
            mime_type=mime_type,
            prompt=prompt,
            response_schema=response_schema,
        )
    except DependencyUnavailable:
        raise
    except Exception as exc:
        logger.warning("Gemini voice extraction failed: %s", exc)
        raise ExternalServiceFailed(
            "Could not analyze voice recording. Please try again.",
            context={"reason": str(exc)},
        ) from exc


def _sanitize_transaction(tx: VoiceTransactionData | None) -> None:
    if tx is not None and tx.amount is not None and tx.amount <= Decimal("0"):
        tx.amount = None


async def extract_customer_voice(
    *,
    audio_bytes: bytes,
    mime_type: str,
    customer_name: str,
) -> VoiceCustomerExtraction:
    """Extracts structured voice action and payload for a known customer."""
    prompt = (
        f"You are interpreting a kirana shopkeeper's voice command for customer '{customer_name}'.\n"
        f"{_TRANSACTION_RULE}"
    )
    result = await generate_structured_from_audio(
        audio_bytes=audio_bytes,
        mime_type=mime_type,
        prompt=prompt,
        response_schema=VoiceCustomerExtraction,
    )
    _sanitize_transaction(result.transaction)
    return result


async def extract_voice(
    *,
    audio_bytes: bytes,
    mime_type: str,
) -> VoiceExtraction:
    """Extracts structured voice action, customer reference, and payload."""
    prompt = (
        "You are interpreting a kirana shopkeeper's voice command.\n"
        "Determine:\n"
        "- customer_query: the customer's name, nickname/alias, or phone number as spoken "
        "(e.g. 'Ramesh', 'Temple Ramesh', 'Ramesh Kumar', '9876543210'). "
        "Preserve the exact name/alias without translating it. Return null if no customer is mentioned.\n"
        f"{_TRANSACTION_RULE}"
    )
    result = await generate_structured_from_audio(
        audio_bytes=audio_bytes,
        mime_type=mime_type,
        prompt=prompt,
        response_schema=VoiceExtraction,
    )
    _sanitize_transaction(result.transaction)
    if result.customer_query is not None:
        cleaned = " ".join(result.customer_query.strip().split())
        result.customer_query = cleaned or None
    return result
