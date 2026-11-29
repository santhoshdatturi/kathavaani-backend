import asyncio
import json
import logging
from collections.abc import Sequence
from decimal import Decimal

from google import genai
from google.genai import types as genai_types
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import settings
from src.core.errors import DependencyUnavailable, ErrorCode, ExternalServiceFailed
from src.models.customer import Customer, CustomerRead, CustomerResolutionResult
from src.models.ledger_party import EntityResolutionStatus
from src.models.supplier import Supplier, SupplierRead, SupplierResolutionResult
from src.models.voice import (
    VoiceAction,
    VoiceCandidateSelection,
    VoiceCustomerExtraction,
    VoiceCustomerTransactionData,
    VoiceExtraction,
    VoiceResponse,
    VoiceSupplierExtraction,
    VoiceSupplierTransactionData,
)
from src.services import party_service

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


def _sanitize_tx(
    tx: VoiceCustomerTransactionData | VoiceSupplierTransactionData | None,
) -> None:
    if tx is not None and tx.amount is not None and tx.amount <= Decimal("0"):
        tx.amount = None


def _clean_error_message(action: VoiceAction, raw: str | None) -> str | None:
    if action != VoiceAction.UNKNOWN:
        return None
    if raw is not None:
        cleaned = " ".join(raw.strip().split())
        if cleaned:
            return cleaned
    return "Could not understand the command. Please speak clearly again."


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
        "- action: 'customer_transaction' if recording credit or payment; 'unknown' if unintelligible or unrelated.\n"
        "- transaction (when action is 'customer_transaction'):\n"
        "  - type: 'credit_given' when adding credit/dues to the customer's account "
        "(e.g. 'add 200', '200 add cheyyi', '200 likh do', '200 udhar'); "
        "'payment_received' when the customer paid money "
        "(e.g. 'paid 100', '100 ichadu', '100 diya', 'received 100'). Return null if unclear.\n"
        "  - amount: positive numeric rupee amount (e.g. 200 or 12.50), or null if unclear.\n"
        "- error_message (when action is 'unknown'): brief clear prompt asking the user to say it again clearly.\n"
        "Never guess or invent values."
    )
    result = await generate_structured_from_audio(
        audio_bytes=audio_bytes,
        mime_type=mime_type,
        prompt=prompt,
        response_schema=VoiceCustomerExtraction,
    )
    _sanitize_tx(result.transaction)
    if result.action == VoiceAction.UNKNOWN:
        result.transaction = None
    result.error_message = _clean_error_message(result.action, result.error_message)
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
        "- action: 'supplier_transaction' if recording supplier credit or payment; 'unknown' if unintelligible or unrelated.\n"
        "- transaction (when action is 'supplier_transaction'):\n"
        "  - type: 'credit_received' when the shopkeeper owes the supplier for goods/stock "
        "(e.g. 'I owe 2000', 'add 2000 credit', '2000 baki hai'); "
        "'payment_made' when the shopkeeper paid the supplier "
        "(e.g. 'paid 1000', 'gave 500'). Return null if unclear.\n"
        "  - amount: positive numeric rupee amount (e.g. 2000 or 150.50), or null if unclear.\n"
        "- error_message (when action is 'unknown'): brief clear prompt asking the user to say it again clearly.\n"
        "Never guess or invent values."
    )
    result = await generate_structured_from_audio(
        audio_bytes=audio_bytes,
        mime_type=mime_type,
        prompt=prompt,
        response_schema=VoiceSupplierExtraction,
    )
    _sanitize_tx(result.transaction)
    if result.action == VoiceAction.UNKNOWN:
        result.transaction = None
    result.error_message = _clean_error_message(result.action, result.error_message)
    return result


def _clean_variants(variants: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in variants:
        variant = " ".join(raw.strip().split())
        key = variant.lower()
        if variant and key not in seen:
            seen.add(key)
            cleaned.append(variant)
            if len(cleaned) >= 5:
                break
    return cleaned


def _select_party_candidates_sync(
    *,
    api_key: str,
    prompt: str,
) -> VoiceCandidateSelection:
    with genai.Client(api_key=api_key) as client:
        response = client.models.generate_content(
            model=settings.GEMINI_MODEL,
            contents=[prompt],
            config=genai_types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=VoiceCandidateSelection,
                temperature=0.0,
            ),
        )

    raw_text = (response.text or "").strip()
    if not raw_text:
        return VoiceCandidateSelection()
    return VoiceCandidateSelection.model_validate_json(raw_text)


async def _select_party_candidates_ai(
    *,
    party_role: str,
    party_variants: Sequence[str],
    candidates: Sequence[dict[str, object]],
) -> list[str]:
    """Text-only Stage 2 call picking 0, 1, or multiple candidate IDs when scores < 85."""
    if not candidates or not settings.GEMINI_API_KEY:
        return []

    candidate_payload = json.dumps(list(candidates), ensure_ascii=False)
    variants_payload = json.dumps(list(party_variants), ensure_ascii=False)
    prompt = (
        f"You are matching a kirana shopkeeper's spoken {party_role} reference against saved ledger records.\n"
        f"Spoken reference variants: {variants_payload}\n"
        f"Database candidates (JSON): {candidate_payload}\n"
        "Matching rules:\n"
        "- Match Indian spelling/phonetic equivalents (e.g. Lakshmi <-> Laxmi, Subbaiah <-> Subbayya, "
        "Santosh <-> Santhosh, Reddy <-> Reddi, Sri <-> Sree, ksh <-> x, ph <-> f, th <-> t).\n"
        "- Match shortened or expanded business names where middle/descriptor words are omitted or added "
        "(e.g. 'Lakshmi Mill' <-> 'Laxmi Rice Mill', 'Subbaiah Limited' <-> 'Subbayya Ltd', 'Ramesh' <-> 'Ramesh Traders').\n"
        "- Include any plausibly matching candidate ID(s) so the user can confirm; return [] ONLY if none plausibly match.\n"
        "- Only return `id` values present in the candidates JSON."
    )
    try:
        selection = await asyncio.to_thread(
            _select_party_candidates_sync,
            api_key=settings.GEMINI_API_KEY,
            prompt=prompt,
        )
    except Exception as exc:
        logger.warning("Gemini candidate disambiguation failed: %s", exc)
        return []

    valid_ids = {str(c["id"]) for c in candidates if "id" in c}
    picked: list[str] = []
    seen: set[str] = set()
    for raw_id in selection.selected_ids:
        cid = str(raw_id).strip()
        if cid in valid_ids and cid not in seen:
            seen.add(cid)
            picked.append(cid)
            if len(picked) >= 5:
                break
    return picked


async def _resolve_party_for_voice[TParty: Customer | Supplier](
    *,
    db: AsyncSession,
    model: type[TParty],
    user_id: str,
    party_role: str,
    party_variants: Sequence[str],
) -> tuple[EntityResolutionStatus, TParty | None, list[TParty], str | None]:
    if not party_variants:
        return EntityResolutionStatus.NOT_FOUND, None, [], None

    scored = await party_service.rank_party_candidates(
        db,
        model,
        user_id,
        party_variants,
        min_score=45.0,
        limit=10,
    )
    if not scored:
        return EntityResolutionStatus.NOT_FOUND, None, [], None

    strong = [item for item in scored if item.score >= 85.0]
    if len(strong) == 1:
        return (
            EntityResolutionStatus.MATCHED,
            strong[0].party,
            [],
            strong[0].matched_by,
        )
    if len(strong) > 1:
        return (
            EntityResolutionStatus.AMBIGUOUS,
            None,
            [item.party for item in strong[:5]],
            strong[0].matched_by,
        )

    # Use short 1-based IDs ("1", "2", ...) so lite models don't drop/mangle long UUIDs.
    by_short_id = {str(idx): item.party for idx, item in enumerate(scored, start=1)}
    candidate_payload: list[dict[str, object]] = [
        {
            "id": str(idx),
            "name": item.party.name,
            "aliases": item.party.aliases,
        }
        for idx, item in enumerate(scored, start=1)
    ]
    selected_ids = await _select_party_candidates_ai(
        party_role=party_role,
        party_variants=party_variants,
        candidates=candidate_payload,
    )
    picked = [by_short_id[cid] for cid in selected_ids if cid in by_short_id]
    if len(picked) == 1:
        return EntityResolutionStatus.MATCHED, picked[0], [], "ai"
    if len(picked) > 1:
        return EntityResolutionStatus.AMBIGUOUS, None, picked[:5], "ai"
    return EntityResolutionStatus.NOT_FOUND, None, [], None


async def extract_voice(
    *,
    db: AsyncSession,
    user_id: str,
    audio_bytes: bytes,
    mime_type: str,
) -> VoiceResponse:
    """Extracts customer or supplier voice command and resolves the target party."""
    prompt = (
        "You are interpreting a kirana shopkeeper's voice command.\n"
        f"{_LANGUAGE_NOTE}\n"
        "Extract structured fields according to the response schema.\n"
        "Only set action to 'customer_transaction' or 'supplier_transaction' when the spoken command is clear; "
        "do NOT default to customer_transaction—if the audio is unintelligible, incomplete, or ambiguous between "
        "customer and supplier, set action to 'unknown' and fill error_message telling the user to say it clearly again.\n"
        "Examples for party_variants (primary spoken form first):\n"
        "- 'Subbaiah Limited' -> ['Subbaiah Limited', 'Subbayya Ltd', 'Subbaiah Ltd', 'Subbayya Limited']\n"
        "- 'Lakshmi Mill' -> ['Lakshmi Mill', 'Laxmi Mill', 'Lakshmi Mills']\n"
        "- 'Santosh' -> ['Santosh', 'Santhosh']\n"
        "- 'Ramesh Reddy' -> ['Ramesh Reddy', 'Ramesh Reddi', 'Ramesh Redy']\n"
        "- 'Sri Sai Traders' -> ['Sri Sai Traders', 'Sree Sai Traders']\n"
        "- '9000011111' -> ['9000011111']\n"
        "Examples for customer actions: 'Ramesh account lo 200 add cheyyi' -> customer_transaction/credit_given 200; "
        "'Ramesh paid 100' -> customer_transaction/payment_received 100.\n"
        "Examples for supplier actions: 'I owe the rice supplier 2000' -> supplier_transaction/credit_received 2000; "
        "'paid milk supplier 500' -> supplier_transaction/payment_made 500.\n"
        "Never guess or invent values."
    )
    extracted = await generate_structured_from_audio(
        audio_bytes=audio_bytes,
        mime_type=mime_type,
        prompt=prompt,
        response_schema=VoiceExtraction,
    )
    _sanitize_tx(extracted.customer_transaction)
    _sanitize_tx(extracted.supplier_transaction)
    if extracted.action == VoiceAction.CUSTOMER_TRANSACTION:
        extracted.supplier_transaction = None
    elif extracted.action == VoiceAction.SUPPLIER_TRANSACTION:
        extracted.customer_transaction = None
    else:
        extracted.customer_transaction = None
        extracted.supplier_transaction = None

    variants = (
        _clean_variants(extracted.party_variants)
        if extracted.action != VoiceAction.UNKNOWN
        else []
    )
    party_query = variants[0] if variants else None
    error_message = _clean_error_message(extracted.action, extracted.error_message)

    customer_resolution: CustomerResolutionResult | None = None
    supplier_resolution: SupplierResolutionResult | None = None

    if extracted.action == VoiceAction.CUSTOMER_TRANSACTION:
        status_val, matched, candidates, matched_by = await _resolve_party_for_voice(
            db=db,
            model=Customer,
            user_id=user_id,
            party_role="customer",
            party_variants=variants,
        )
        customer_resolution = CustomerResolutionResult(
            status=status_val,
            customer=CustomerRead.model_validate(matched)
            if matched is not None
            else None,
            candidates=[CustomerRead.model_validate(c) for c in candidates],
            matched_by=matched_by,
        )
    elif extracted.action == VoiceAction.SUPPLIER_TRANSACTION:
        status_val, matched, candidates, matched_by = await _resolve_party_for_voice(
            db=db,
            model=Supplier,
            user_id=user_id,
            party_role="supplier",
            party_variants=variants,
        )
        supplier_resolution = SupplierResolutionResult(
            status=status_val,
            supplier=SupplierRead.model_validate(matched)
            if matched is not None
            else None,
            candidates=[SupplierRead.model_validate(c) for c in candidates],
            matched_by=matched_by,
        )

    return VoiceResponse(
        action=extracted.action,
        party_query=party_query,
        customer_transaction=extracted.customer_transaction,
        supplier_transaction=extracted.supplier_transaction,
        customer_resolution=customer_resolution,
        supplier_resolution=supplier_resolution,
        error_message=error_message,
    )
