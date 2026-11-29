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
from src.models.ledger_party import EntityResolutionStatus, PartyKind
from src.models.supplier import Supplier, SupplierRead, SupplierResolutionResult
from src.models.voice import (
    ReminderAmountMode,
    ReminderTone,
    VoiceAction,
    VoiceBatchExtractionItem,
    VoiceBatchItem,
    VoiceCandidateSelection,
    VoiceCustomerExtraction,
    VoiceCustomerTransactionData,
    VoiceExtraction,
    VoicePartyDetails,
    VoicePartyExtraction,
    VoiceReminderFilter,
    VoiceReminderMode,
    VoiceReminderPayload,
    VoiceResponse,
    VoiceSupplierExtraction,
    VoiceSupplierTransactionData,
)
from src.services import customer_service, party_service, reminder_service

logger = logging.getLogger(__name__)

_LANGUAGE_NOTE = (
    "Language context: the shopkeeper may speak in ANY language—including Telugu, Hindi, Tamil, "
    "Kannada, Malayalam, Bengali, Marathi, Gujarati, Punjabi, Odia, Assamese, Urdu, English, "
    "regional dialects, or mixed/code-switched speech (e.g., Tenglish, Hinglish, Tanglish, Kanglish)—"
    "and may switch languages mid-sentence or between commands. "
    "Interpret intent semantically across whatever language(s) are spoken; any language phrases shown "
    "below are purely illustrative examples, never a closed list."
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


def _clean_phone_value(raw: str | None) -> str | None:
    if raw is None:
        return None
    phone_raw = raw.strip()
    digits = "".join(ch for ch in phone_raw if ch.isdigit())
    return (f"+{digits}" if phone_raw.startswith("+") else digits)[:20] or None


def _clean_aliases_text(raw: str | None) -> str | None:
    if raw is None:
        return None
    seen: set[str] = set()
    items: list[str] = []
    for part in raw.split(","):
        cleaned = " ".join(part.strip().split())[:120]
        key = cleaned.lower()
        if cleaned and key not in seen:
            seen.add(key)
            items.append(cleaned)
    return ", ".join(items)


def _sanitize_party_details(
    details: VoicePartyDetails | None,
) -> VoicePartyDetails | None:
    if details is None:
        return None
    name = (
        (" ".join(details.name.strip().split())[:120] or None)
        if details.name is not None
        else None
    )
    phone = _clean_phone_value(details.phone)
    clear_phone = bool(details.clear_phone) and phone is None
    aliases_text = _clean_aliases_text(details.aliases_text)

    if name is None and phone is None and not clear_phone and aliases_text is None:
        return None
    return VoicePartyDetails(
        name=name,
        phone=phone,
        clear_phone=clear_phone,
        aliases_text=aliases_text,
    )


async def extract_party_details_voice(
    *,
    audio_bytes: bytes,
    mime_type: str,
    party_kind: PartyKind = PartyKind.CUSTOMER,
    current_name: str | None = None,
    current_phone: str | None = None,
    current_aliases: Sequence[str] | None = None,
) -> VoicePartyExtraction:
    """Extracts profile details or edits for an open customer/supplier form."""
    clean_current_name = (
        (" ".join(current_name.strip().split()) or None)
        if current_name is not None
        else None
    )
    clean_current_phone = _clean_phone_value(current_phone)
    clean_current_aliases_text = ", ".join(
        " ".join(a.strip().split()) for a in (current_aliases or ()) if a.strip()
    )
    current_state_json = json.dumps(
        {
            "name": clean_current_name,
            "phone": clean_current_phone,
            "aliases_text": clean_current_aliases_text or None,
        },
        ensure_ascii=False,
    )
    prompt = (
        f"You are filling or updating a {party_kind.value} profile form for a kirana shopkeeper.\n"
        f"{_LANGUAGE_NOTE}\n"
        f"Current form state (JSON): {current_state_json}\n"
        "Instructions:\n"
        "- Set action='create_party' if the user gave details to fill, add, change, or remove; 'unknown' ONLY if unintelligible.\n"
        "- Update ONLY the specific field(s) the user asked to set/change/remove—keep all untouched fields as null!\n"
        "- Example: if user only says 'change name to Subbayya Ltd', return name='Subbayya Ltd', phone=null, aliases_text=null.\n"
        "- Example: if user says 'add landmark Kadapa highway', return name=null, phone=null, and aliases_text with the existing "
        "aliases_text plus 'Kadapa highway' separated by ', '.\n"
        "- Example: if user says 'change landmark to Kadapa highway', return name=null, phone=null, and aliases_text with the "
        "updated comma-separated aliases (without duplicating the replaced landmark).\n"
        "- Example: if user says 'remove landmarks' / 'clear aliases', return aliases_text=''.\n"
        "- Keep field labels like 'landmark', 'alias', 'name', 'phone' out of values.\n"
        "Never guess or invent values."
    )
    result = await generate_structured_from_audio(
        audio_bytes=audio_bytes,
        mime_type=mime_type,
        prompt=prompt,
        response_schema=VoicePartyExtraction,
    )
    sanitized = _sanitize_party_details(result.party_details)
    if result.action == VoiceAction.UNKNOWN or sanitized is None:
        return VoicePartyExtraction(
            action=VoiceAction.UNKNOWN,
            party_details=None,
            error_message=_clean_error_message(
                VoiceAction.UNKNOWN, result.error_message
            ),
        )

    next_name = (
        sanitized.name
        if sanitized.name is not None
        and sanitized.name.lower() != (clean_current_name or "").lower()
        else None
    )
    next_phone = (
        sanitized.phone
        if sanitized.phone is not None and sanitized.phone != clean_current_phone
        else None
    )
    clear_phone = (
        sanitized.clear_phone and next_phone is None and clean_current_phone is not None
    )
    next_aliases_text = (
        sanitized.aliases_text
        if sanitized.aliases_text is not None
        and sanitized.aliases_text.lower() != clean_current_aliases_text.lower()
        else None
    )

    if (
        next_name is None
        and next_phone is None
        and not clear_phone
        and next_aliases_text is None
    ):
        return VoicePartyExtraction(
            action=VoiceAction.UNKNOWN,
            party_details=None,
            error_message="No changes detected. Please clearly say the field you want to update.",
        )

    return VoicePartyExtraction(
        action=VoiceAction.CREATE_PARTY,
        party_details=VoicePartyDetails(
            name=next_name,
            phone=next_phone,
            clear_phone=clear_phone,
            aliases_text=next_aliases_text,
        ),
        error_message=None,
    )


def _parse_reminder_options(
    reminder_filter: VoiceReminderFilter | None,
) -> tuple[
    ReminderTone, Decimal | None, int | None, ReminderAmountMode, Decimal | None
]:
    if reminder_filter is None:
        return ReminderTone.POLITE, None, None, ReminderAmountMode.OPEN, None
    min_amount = (
        reminder_filter.min_amount
        if reminder_filter.min_amount is not None
        and reminder_filter.min_amount > Decimal("0")
        else None
    )
    requested_amount = (
        reminder_filter.requested_amount
        if reminder_filter.requested_amount is not None
        and reminder_filter.requested_amount > Decimal("0")
        else None
    )
    amount_mode = reminder_filter.amount_mode
    if amount_mode == ReminderAmountMode.SPECIFIED and requested_amount is None:
        amount_mode = ReminderAmountMode.OPEN
    elif requested_amount is not None and amount_mode == ReminderAmountMode.OPEN:
        amount_mode = ReminderAmountMode.SPECIFIED
    if amount_mode != ReminderAmountMode.SPECIFIED:
        requested_amount = None
    return (
        reminder_filter.tone,
        min_amount,
        reminder_filter.top_n,
        amount_mode,
        requested_amount,
    )


async def extract_customer_voice(
    *,
    audio_bytes: bytes,
    mime_type: str,
    customer_name: str,
    db: AsyncSession | None = None,
    user_id: str | None = None,
    customer: Customer | None = None,
) -> VoiceCustomerExtraction:
    """Extracts customer transaction or reminder intent for a known customer."""
    prompt = (
        f"You are interpreting a kirana shopkeeper's voice command for customer '{customer_name}'.\n"
        f"{_LANGUAGE_NOTE}\n"
        "First summarize meaning and tense in `spoken_intent`, then classify:\n"
        "- 'payment_request': user wants to collect/request payment, send QR/message/WhatsApp/reminder, "
        "or says the customer wants/promised/will pay later.\n"
        "  - reminder_filter.amount_mode: 'full' if full balance requested, 'specified' (+ requested_amount) "
        "if a specific amount is stated, else 'open'.\n"
        "- 'customer_transaction': ONLY when a credit or payment ALREADY happened (past/completed).\n"
        "  - transaction.type: 'credit_given' (added credit) or 'payment_received' (customer already paid).\n"
        "- 'unknown': only if unintelligible or unrelated (set brief error_message).\n"
        "Never invent values."
    )
    result = await generate_structured_from_audio(
        audio_bytes=audio_bytes,
        mime_type=mime_type,
        prompt=prompt,
        response_schema=VoiceCustomerExtraction,
    )
    _sanitize_tx(result.transaction)
    if result.action == VoiceAction.PAYMENT_REQUEST:
        result.transaction = None
        (
            tone,
            _,
            _,
            amount_mode,
            requested_amount,
        ) = _parse_reminder_options(result.reminder_filter)
        if db is not None and user_id is not None and customer is not None:
            result.reminder = await reminder_service.build_reminder_payload(
                db,
                user_id,
                customers=[customer],
                mode=VoiceReminderMode.SINGLE,
                tone=tone,
                amount_mode=amount_mode,
                requested_amount=requested_amount,
            )
    else:
        result.reminder_filter = None
        result.reminder = None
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


async def _resolve_scored_candidates(
    *,
    candidates: Sequence[tuple[PartyKind, Customer | Supplier, float, str]],
    party_role: str,
    party_variants: Sequence[str],
) -> tuple[list[tuple[PartyKind, Customer | Supplier]], str | None]:
    if not candidates:
        return [], None

    strong = [item for item in candidates if item[2] >= 85.0]
    if strong:
        return [(k, p) for k, p, _, _ in strong[:5]], strong[0][3]

    top = list(candidates[:10])
    # Use short 1-based IDs ("1", "2", ...) so lite models don't drop/mangle long UUIDs.
    by_short_id = {str(idx): (k, p) for idx, (k, p, _, _) in enumerate(top, start=1)}
    candidate_payload: list[dict[str, object]] = [
        {
            "id": str(idx),
            "type": kind.value,
            "name": party.name,
            "aliases": party.aliases,
        }
        for idx, (kind, party, _, _) in enumerate(top, start=1)
    ]
    selected_ids = await _select_party_candidates_ai(
        party_role=party_role,
        party_variants=party_variants,
        candidates=candidate_payload,
    )
    picked = [by_short_id[cid] for cid in selected_ids if cid in by_short_id]
    return picked[:5], "ai" if picked else None


async def _rank_party_pool(
    *,
    db: AsyncSession,
    user_id: str,
    party_variants: Sequence[str],
    include_customers: bool,
    include_suppliers: bool,
) -> list[tuple[PartyKind, Customer | Supplier, float, str]]:
    if not party_variants:
        return []
    combined: list[tuple[PartyKind, Customer | Supplier, float, str]] = []
    if include_customers:
        c_scored = await party_service.rank_party_candidates(
            db, Customer, user_id, party_variants, min_score=45.0, limit=10
        )
        combined.extend(
            (PartyKind.CUSTOMER, item.party, item.score, item.matched_by)
            for item in c_scored
        )
    if include_suppliers:
        s_scored = await party_service.rank_party_candidates(
            db, Supplier, user_id, party_variants, min_score=45.0, limit=10
        )
        combined.extend(
            (PartyKind.SUPPLIER, item.party, item.score, item.matched_by)
            for item in s_scored
        )
    combined.sort(key=lambda item: item[2], reverse=True)
    return combined


def _build_resolution_results(
    selected: Sequence[tuple[PartyKind, Customer | Supplier]],
    matched_by: str | None,
    *,
    include_customers: bool,
    include_suppliers: bool,
) -> tuple[CustomerResolutionResult | None, SupplierResolutionResult | None]:
    cust_matches = [
        p for k, p in selected if k == PartyKind.CUSTOMER and isinstance(p, Customer)
    ]
    sup_matches = [
        p for k, p in selected if k == PartyKind.SUPPLIER and isinstance(p, Supplier)
    ]
    total_selected = len(cust_matches) + len(sup_matches)

    cust_res: CustomerResolutionResult | None = None
    if include_customers:
        if not cust_matches:
            cust_res = CustomerResolutionResult(status=EntityResolutionStatus.NOT_FOUND)
        elif total_selected == 1:
            cust_res = CustomerResolutionResult(
                status=EntityResolutionStatus.MATCHED,
                customer=CustomerRead.model_validate(cust_matches[0]),
                matched_by=matched_by,
            )
        else:
            cust_res = CustomerResolutionResult(
                status=EntityResolutionStatus.AMBIGUOUS,
                candidates=[CustomerRead.model_validate(c) for c in cust_matches],
                matched_by=matched_by,
            )

    sup_res: SupplierResolutionResult | None = None
    if include_suppliers:
        if not sup_matches:
            sup_res = SupplierResolutionResult(status=EntityResolutionStatus.NOT_FOUND)
        elif total_selected == 1:
            sup_res = SupplierResolutionResult(
                status=EntityResolutionStatus.MATCHED,
                supplier=SupplierRead.model_validate(sup_matches[0]),
                matched_by=matched_by,
            )
        else:
            sup_res = SupplierResolutionResult(
                status=EntityResolutionStatus.AMBIGUOUS,
                candidates=[SupplierRead.model_validate(s) for s in sup_matches],
                matched_by=matched_by,
            )

    return cust_res, sup_res


async def _resolve_search_and_transactions(
    *,
    db: AsyncSession,
    user_id: str,
    party_variants: Sequence[str],
    include_customers: bool,
    include_suppliers: bool,
    party_role: str,
) -> tuple[CustomerResolutionResult | None, SupplierResolutionResult | None]:
    if not party_variants:
        return _build_resolution_results(
            [],
            None,
            include_customers=include_customers,
            include_suppliers=include_suppliers,
        )

    combined = await _rank_party_pool(
        db=db,
        user_id=user_id,
        party_variants=party_variants,
        include_customers=include_customers,
        include_suppliers=include_suppliers,
    )
    selected, matched_by = await _resolve_scored_candidates(
        candidates=combined,
        party_role=party_role,
        party_variants=party_variants,
    )
    return _build_resolution_results(
        selected,
        matched_by,
        include_customers=include_customers,
        include_suppliers=include_suppliers,
    )


_MAX_BATCH_ITEMS = 10


def _infer_batch_party_kind(
    raw_items: Sequence[VoiceBatchExtractionItem],
) -> PartyKind:
    for item in raw_items:
        if item.action == VoiceAction.SUPPLIER_TRANSACTION:
            return PartyKind.SUPPLIER
        if item.action == VoiceAction.CUSTOMER_TRANSACTION:
            return PartyKind.CUSTOMER
    return PartyKind.CUSTOMER


async def _resolve_batch_items(
    *,
    db: AsyncSession,
    user_id: str,
    raw_items: Sequence[VoiceBatchExtractionItem],
) -> list[VoiceBatchItem]:
    batch_kind = _infer_batch_party_kind(raw_items)
    allowed_tx = (
        VoiceAction.SUPPLIER_TRANSACTION
        if batch_kind == PartyKind.SUPPLIER
        else VoiceAction.CUSTOMER_TRANSACTION
    )

    prepared: list[
        tuple[
            VoiceAction,
            VoiceBatchExtractionItem,
            list[str],
            list[tuple[PartyKind, Customer | Supplier, float, str]],
        ]
    ] = []

    for item in raw_items:
        if item.action != allowed_tx:
            continue
        _sanitize_tx(item.customer_transaction)
        _sanitize_tx(item.supplier_transaction)
        if batch_kind == PartyKind.SUPPLIER:
            item.customer_transaction = None
        else:
            item.supplier_transaction = None
        variants = _clean_variants(item.party_variants)
        pool = await _rank_party_pool(
            db=db,
            user_id=user_id,
            party_variants=variants,
            include_customers=batch_kind == PartyKind.CUSTOMER,
            include_suppliers=batch_kind == PartyKind.SUPPLIER,
        )
        prepared.append((item.action, item, variants, pool))
        if len(prepared) >= _MAX_BATCH_ITEMS:
            break

    async def _resolve_entry(
        entry: tuple[
            VoiceAction,
            VoiceBatchExtractionItem,
            list[str],
            list[tuple[PartyKind, Customer | Supplier, float, str]],
        ],
    ) -> VoiceBatchItem:
        action, item, variants, pool = entry
        is_supplier = action == VoiceAction.SUPPLIER_TRANSACTION
        selected, matched_by = await _resolve_scored_candidates(
            candidates=pool,
            party_role="supplier" if is_supplier else "customer",
            party_variants=variants,
        )
        cust_res, sup_res = _build_resolution_results(
            selected,
            matched_by,
            include_customers=not is_supplier,
            include_suppliers=is_supplier,
        )
        return VoiceBatchItem(
            action=action,
            party_query=variants[0] if variants else None,
            customer_transaction=item.customer_transaction,
            supplier_transaction=item.supplier_transaction,
            customer_resolution=cust_res,
            supplier_resolution=sup_res,
        )

    return list(await asyncio.gather(*(_resolve_entry(e) for e in prepared)))


async def _resolve_single_action_response(
    *,
    db: AsyncSession,
    user_id: str,
    extracted: VoiceExtraction,
) -> VoiceResponse:
    create_actions = {
        VoiceAction.CREATE_CUSTOMER,
        VoiceAction.CREATE_SUPPLIER,
        VoiceAction.CREATE_PARTY,
    }
    search_actions = {
        VoiceAction.SEARCH_CUSTOMER,
        VoiceAction.SEARCH_SUPPLIER,
        VoiceAction.SEARCH_PARTY,
    }
    party_details: VoicePartyDetails | None = None
    if extracted.action == VoiceAction.CUSTOMER_TRANSACTION:
        extracted.supplier_transaction = None
    elif extracted.action == VoiceAction.SUPPLIER_TRANSACTION:
        extracted.customer_transaction = None
    elif extracted.action in create_actions:
        extracted.customer_transaction = None
        extracted.supplier_transaction = None
        party_details = (
            _sanitize_party_details(extracted.party_details) or VoicePartyDetails()
        )
    else:
        extracted.customer_transaction = None
        extracted.supplier_transaction = None

    resolvable_actions = {
        VoiceAction.CUSTOMER_TRANSACTION,
        VoiceAction.SUPPLIER_TRANSACTION,
        VoiceAction.PAYMENT_REQUEST,
        *search_actions,
    }
    variants = (
        _clean_variants(extracted.party_variants)
        if extracted.action in resolvable_actions
        else []
    )
    party_query = variants[0] if variants else None
    error_message = _clean_error_message(extracted.action, extracted.error_message)

    customer_resolution: CustomerResolutionResult | None = None
    supplier_resolution: SupplierResolutionResult | None = None
    reminder: VoiceReminderPayload | None = None

    if extracted.action == VoiceAction.PAYMENT_REQUEST:
        (
            tone,
            min_amount,
            top_n,
            amount_mode,
            requested_amount,
        ) = _parse_reminder_options(extracted.reminder_filter)
        if variants:
            customer_resolution, _ = await _resolve_search_and_transactions(
                db=db,
                user_id=user_id,
                party_variants=variants,
                include_customers=True,
                include_suppliers=False,
                party_role="customer",
            )
            matched_customers: list[Customer] = []
            if (
                customer_resolution is not None
                and customer_resolution.status == EntityResolutionStatus.MATCHED
                and customer_resolution.customer is not None
            ):
                owned = await customer_service.get_owned_customer(
                    db, user_id, customer_resolution.customer.id
                )
                matched_customers = [owned]
            reminder = await reminder_service.build_reminder_payload(
                db,
                user_id,
                customers=matched_customers,
                mode=VoiceReminderMode.SINGLE,
                tone=tone,
                amount_mode=amount_mode,
                requested_amount=requested_amount,
            )
        else:
            overdue = await reminder_service.list_overdue_customers(
                db, user_id, min_amount=min_amount, top_n=top_n
            )
            reminder = await reminder_service.build_reminder_payload(
                db,
                user_id,
                customers=overdue,
                mode=VoiceReminderMode.FILTERED,
                tone=tone,
                amount_mode=amount_mode,
                requested_amount=requested_amount,
                min_amount=min_amount,
                top_n=top_n,
            )
    elif extracted.action in {
        VoiceAction.CUSTOMER_TRANSACTION,
        VoiceAction.SEARCH_CUSTOMER,
    }:
        (
            customer_resolution,
            supplier_resolution,
        ) = await _resolve_search_and_transactions(
            db=db,
            user_id=user_id,
            party_variants=variants,
            include_customers=True,
            include_suppliers=False,
            party_role="customer",
        )
    elif extracted.action in {
        VoiceAction.SUPPLIER_TRANSACTION,
        VoiceAction.SEARCH_SUPPLIER,
    }:
        (
            customer_resolution,
            supplier_resolution,
        ) = await _resolve_search_and_transactions(
            db=db,
            user_id=user_id,
            party_variants=variants,
            include_customers=False,
            include_suppliers=True,
            party_role="supplier",
        )
    elif extracted.action == VoiceAction.SEARCH_PARTY:
        (
            customer_resolution,
            supplier_resolution,
        ) = await _resolve_search_and_transactions(
            db=db,
            user_id=user_id,
            party_variants=variants,
            include_customers=True,
            include_suppliers=True,
            party_role="customer or supplier",
        )

    return VoiceResponse(
        action=extracted.action,
        party_query=party_query,
        customer_transaction=extracted.customer_transaction,
        supplier_transaction=extracted.supplier_transaction,
        customer_resolution=customer_resolution,
        supplier_resolution=supplier_resolution,
        party_details=party_details,
        reminder=reminder,
        error_message=error_message,
    )


async def extract_voice(
    *,
    db: AsyncSession,
    user_id: str,
    audio_bytes: bytes,
    mime_type: str,
) -> VoiceResponse:
    """Extracts single or multi-entry voice ledger transactions, party creation, or party search commands."""
    prompt = (
        "You are interpreting a kirana shopkeeper's voice command.\n"
        f"{_LANGUAGE_NOTE}\n"
        "First summarize meaning and tense in `spoken_intent`, then classify `action` and extract structured fields.\n"
        "1. Payment Request / QR / Reminder (`payment_request`):\n"
        "- Choose when asking to request/collect money, send a QR, payment link, message, WhatsApp, or reminder—"
        "including when a customer wants, intends, or promised to pay later (not yet paid). Never log future/wanted payments as transactions.\n"
        "- Set `reminder_filter`: `amount_mode`='specified' (+ `requested_amount`) when an amount is requested/promised "
        "(e.g. 'Ramesh wants to send 400 rupees have to send QR' -> requested_amount=400), 'full' for full balance, or 'open' otherwise.\n"
        "- For overdue-list requests ('Remind top 3 overdue customers', 'over 1000'), leave `party_variants=[]` and set `top_n` or `min_amount`.\n"
        "2. Question / Search (`search_party` / `search_customer` / `search_supplier`):\n"
        "- Use for any balance question, account enquiry, or open/find request with no transaction to record "
        "(e.g. 'How much do I pay Subbayya?', 'Ramesh kitna dega?', 'Open 9876543210').\n"
        "- Default to `search_party` (searches both) unless 'customer' (`search_customer`) or 'supplier'/'vendor' (`search_supplier`) is explicitly stated.\n"
        "3. Party Creation (`create_customer` / `create_supplier` / `create_party`):\n"
        "- E.g. 'Add customer Ramesh Kumar 9876543210 Temple Ramesh' -> `create_customer`, "
        "'Add supplier Subbayya Ltd 2390857023' -> `create_supplier`, or `create_party` if customer/supplier is unspecified.\n"
        "4. Completed Transactions (`customer_transaction` / `supplier_transaction` / `batch`):\n"
        "- ONLY when money or goods ALREADY changed hands. Default completed transactions to customer unless supplier/vendor/mill is indicated.\n"
        "- Examples: 'Ramesh account lo 200 add cheyyi' -> customer/credit_given 200; 'Ramesh paid 100' -> customer/payment_received 100; "
        "'I owe rice supplier 2000' -> supplier/credit_received 2000; 'paid milk supplier 500' -> supplier/payment_made 500.\n"
        "- If 2+ completed entries of ONE party kind are spoken together ('Ramesh credit 3300, Santosh 5000'), set `action='batch'` and populate `batch_items`.\n"
        "5. `unknown`: only if unintelligible or incomplete (set brief `error_message`).\n"
        "For `party_variants`, put the exact spoken name/phone first plus up to 4 Indian phonetic spellings "
        "(e.g. ['Subbaiah Limited', 'Subbayya Ltd'], ['Lakshmi Mill', 'Laxmi Mill'], ['Sri Sai Traders', 'Sree Sai Traders']).\n"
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

    if extracted.action == VoiceAction.BATCH:
        batch_items = await _resolve_batch_items(
            db=db,
            user_id=user_id,
            raw_items=extracted.batch_items,
        )
        if not batch_items:
            return VoiceResponse(
                action=VoiceAction.UNKNOWN,
                error_message=_clean_error_message(
                    VoiceAction.UNKNOWN, extracted.error_message
                ),
            )
        if len(batch_items) == 1:
            only = batch_items[0]
            return VoiceResponse(
                action=only.action,
                party_query=only.party_query,
                customer_transaction=only.customer_transaction,
                supplier_transaction=only.supplier_transaction,
                customer_resolution=only.customer_resolution,
                supplier_resolution=only.supplier_resolution,
                error_message=None,
            )
        return VoiceResponse(
            action=VoiceAction.BATCH,
            batch_items=batch_items,
            error_message=None,
        )

    return await _resolve_single_action_response(
        db=db,
        user_id=user_id,
        extracted=extracted,
    )
