import asyncio
import logging
from decimal import Decimal

from google import genai
from google.genai import types as genai_types
from sqlmodel import SQLModel

from src.core.config import settings
from src.core.errors import DependencyUnavailable, ErrorCode, ExternalServiceFailed
from src.models.voice import (
    VoiceAction,
    VoiceCustomerExtraction,
    VoiceCustomerTransactionData,
    VoiceExtraction,
    VoiceSupplierExtraction,
    VoiceSupplierTransactionData,
)

logger = logging.getLogger(__name__)

_LANGUAGE_NOTE = (
    "The shopkeeper may speak in Telugu, Hindi, Tamil, Kannada, Malayalam, Bengali, "
    "Marathi, Gujarati, Punjabi, Odia, Assamese, Urdu, English, or mixed-language speech."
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


def _generate_structured_sync[TModel: SQLModel](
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


async def generate_structured_from_audio[TModel: SQLModel](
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


def _sanitize_tx(
    tx: VoiceCustomerTransactionData | VoiceSupplierTransactionData | None,
) -> None:
    if tx is not None and tx.amount is not None and tx.amount <= Decimal("0"):
        tx.amount = None


async def extract_customer_voice(
    *,
    audio_bytes: bytes,
    mime_type: str,
    customer_name: str,
) -> VoiceCustomerExtraction:
    """Extracts structured customer transaction data for a known customer."""
    prompt = (
        f"You are interpreting a kirana shopkeeper's voice command for customer '{customer_name}'.\n"
        f"{_LANGUAGE_NOTE}\n"
        "Determine:\n"
        "- action: 'customer_transaction' if recording credit or payment; 'unknown' if unintelligible.\n"
        "- transaction (when action is 'customer_transaction'):\n"
        "  - type: 'credit_given' when adding credit/dues to the customer's account "
        "(e.g. 'add 200', '200 add cheyyi', '200 likh do', '200 udhar'); "
        "'payment_received' when the customer paid money "
        "(e.g. 'paid 100', '100 ichadu', '100 diya', 'received 100'). Return null if unclear.\n"
        "  - amount: positive numeric rupee amount (e.g. 200 or 12.50), or null if unclear.\n"
        "Never guess or invent values."
    )
    result = await generate_structured_from_audio(
        audio_bytes=audio_bytes,
        mime_type=mime_type,
        prompt=prompt,
        response_schema=VoiceCustomerExtraction,
    )
    _sanitize_tx(result.transaction)
    return result


async def extract_supplier_voice(
    *,
    audio_bytes: bytes,
    mime_type: str,
    supplier_name: str,
) -> VoiceSupplierExtraction:
    """Extracts structured supplier transaction data for a known supplier."""
    prompt = (
        f"You are interpreting a kirana shopkeeper's voice command for supplier '{supplier_name}'.\n"
        f"{_LANGUAGE_NOTE}\n"
        "Determine:\n"
        "- action: 'supplier_transaction' if recording supplier credit or payment; 'unknown' if unintelligible.\n"
        "- transaction (when action is 'supplier_transaction'):\n"
        "  - type: 'credit_received' when the shopkeeper owes the supplier for goods/stock "
        "(e.g. 'I owe 2000', 'add 2000 credit', '2000 baki hai'); "
        "'payment_made' when the shopkeeper paid the supplier "
        "(e.g. 'paid 1000', 'gave 500'). Return null if unclear.\n"
        "  - amount: positive numeric rupee amount (e.g. 2000 or 150.50), or null if unclear.\n"
        "Never guess or invent values."
    )
    result = await generate_structured_from_audio(
        audio_bytes=audio_bytes,
        mime_type=mime_type,
        prompt=prompt,
        response_schema=VoiceSupplierExtraction,
    )
    _sanitize_tx(result.transaction)
    return result


async def extract_voice(
    *,
    audio_bytes: bytes,
    mime_type: str,
) -> VoiceExtraction:
    """Extracts customer or supplier voice command."""
    prompt = (
        "You are interpreting a kirana shopkeeper's voice command.\n"
        f"{_LANGUAGE_NOTE}\n"
        "Determine:\n"
        "- action:\n"
        "  - 'supplier_transaction' when the shopkeeper clearly mentions a supplier/wholesaler/vendor "
        "or says they owe someone for stock (e.g. 'I owe the rice supplier 2000 rupees', 'paid milk supplier 500').\n"
        "  - 'customer_transaction' when recording a customer's credit or payment "
        "(e.g. 'Ramesh account lo 200 add cheyyi', 'Ramesh paid 100').\n"
        "  - 'unknown' if unintelligible.\n"
        "- party_query: the spoken customer or supplier name, alias, or phone number "
        "(e.g. 'Ramesh', 'Temple Ramesh', 'rice supplier'). Preserve the exact name without translating. Return null if none.\n"
        "- customer_transaction (populate ONLY when action is 'customer_transaction', else null):\n"
        "  - type: 'credit_given' or 'payment_received' (null if unclear)\n"
        "  - amount: positive rupee decimal (null if unclear)\n"
        "- supplier_transaction (populate ONLY when action is 'supplier_transaction', else null):\n"
        "  - type: 'credit_received' (shopkeeper owes supplier) or 'payment_made' (shopkeeper paid supplier) (null if unclear)\n"
        "  - amount: positive rupee decimal (null if unclear)\n"
        "Never guess or invent values."
    )
    result = await generate_structured_from_audio(
        audio_bytes=audio_bytes,
        mime_type=mime_type,
        prompt=prompt,
        response_schema=VoiceExtraction,
    )
    _sanitize_tx(result.customer_transaction)
    _sanitize_tx(result.supplier_transaction)
    if result.action == VoiceAction.CUSTOMER_TRANSACTION:
        result.supplier_transaction = None
    elif result.action == VoiceAction.SUPPLIER_TRANSACTION:
        result.customer_transaction = None
    if result.party_query is not None:
        cleaned = " ".join(result.party_query.strip().split())
        result.party_query = cleaned or None
    return result
