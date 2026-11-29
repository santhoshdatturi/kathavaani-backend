import asyncio
import json
import logging
from collections.abc import Sequence
from decimal import Decimal
from uuid import UUID

from google import genai
from google.genai import types as genai_types
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from src.core.config import settings
from src.core.constants import SupportedLanguage
from src.models.customer import Customer, CustomerRead
from src.models.voice import (
    ReminderAmountMode,
    ReminderTone,
    VoiceReminderCustomerEntry,
    VoiceReminderMode,
    VoiceReminderPayload,
)
from src.services import auth_service, customer_service

logger = logging.getLogger(__name__)

_LANGUAGE_NAMES: dict[SupportedLanguage, str] = {
    SupportedLanguage.TELUGU: "Telugu",
    SupportedLanguage.HINDI: "Hindi",
    SupportedLanguage.TAMIL: "Tamil",
    SupportedLanguage.KANNADA: "Kannada",
    SupportedLanguage.MALAYALAM: "Malayalam",
    SupportedLanguage.BENGALI: "Bengali",
    SupportedLanguage.MARATHI: "Marathi",
    SupportedLanguage.GUJARATI: "Gujarati",
    SupportedLanguage.PUNJABI: "Punjabi",
    SupportedLanguage.ODIA: "Odia",
    SupportedLanguage.ASSAMESE: "Assamese",
    SupportedLanguage.URDU: "Urdu",
    SupportedLanguage.ENGLISH: "English",
}


class ReminderDraftRequest(BaseModel):
    customer_ids: list[UUID] = Field(min_length=1, max_length=20)
    tone: ReminderTone = ReminderTone.POLITE
    amount_mode: ReminderAmountMode = ReminderAmountMode.OPEN
    requested_amount: Decimal | None = Field(default=None, gt=0)
    language: SupportedLanguage | None = None


class _ReminderDraftItem(BaseModel):
    id: str
    message: str


class _ReminderDraftBatch(BaseModel):
    items: list[_ReminderDraftItem] = Field(default_factory=list)


def _format_amount_plain(amount: Decimal) -> str:
    quantized = amount.quantize(Decimal("0.01"))
    text = f"{quantized:,.2f}"
    if text.endswith(".00"):
        return text[:-3]
    return text


def _clean_optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _resolve_requested_amount(
    balance: Decimal,
    *,
    amount_mode: ReminderAmountMode,
    requested_amount: Decimal | None,
) -> Decimal | None:
    if amount_mode == ReminderAmountMode.FULL:
        return balance.quantize(Decimal("0.01"))
    if (
        amount_mode == ReminderAmountMode.SPECIFIED
        and requested_amount is not None
        and requested_amount > Decimal("0")
    ):
        return requested_amount.quantize(Decimal("0.01"))
    return None


def _build_fallback_message(
    *,
    customer_name: str,
    amount: Decimal,
    requested_amount: Decimal | None,
    shop_name: str | None,
    upi_id: str | None,
    language: SupportedLanguage,
    tone: ReminderTone,
) -> str:
    formatted_total = _format_amount_plain(amount)
    partial_req = (
        _format_amount_plain(requested_amount)
        if requested_amount is not None and requested_amount < amount
        else None
    )
    clean_shop = _clean_optional_text(shop_name)
    clean_upi = _clean_optional_text(upi_id)
    shop_part = f" from {clean_shop}" if clean_shop is not None else ""
    upi_part = f" You can pay via UPI: {clean_upi}." if clean_upi is not None else ""

    if language == SupportedLanguage.TELUGU:
        from_shop = f"{clean_shop} నుండి " if clean_shop is not None else ""
        upi_te = f" UPI ద్వారా చెల్లించండి: {clean_upi}." if clean_upi is not None else ""
        if partial_req is not None:
            return (
                f"నమస్కారం {customer_name} గారు, {from_shop}మీ మొత్తం బాకీ ₹{formatted_total}. "
                f"దయచేసి అందులో ₹{partial_req} పంపగలరు.{upi_te} ధన్యవాదాలు!"
            )
        if tone == ReminderTone.FIRM:
            return (
                f"నమస్కారం {customer_name} గారు, {from_shop}మీ బాకీ మొత్తం ₹{formatted_total} పెండింగ్‌లో ఉంది. "
                f"దయచేసి వీలైనంత త్వరగా చెల్లించండి.{upi_te}"
            )
        return (
            f"నమస్కారం {customer_name} గారు, {from_shop}మీ వద్ద ₹{formatted_total} బాకీ ఉంది. "
            f"వీలు చూసుకుని చెల్లించగలరు.{upi_te} ధన్యవాదాలు!"
        )

    if language == SupportedLanguage.HINDI:
        from_shop = f"{clean_shop} से " if clean_shop is not None else ""
        upi_hi = (
            f" आप UPI ({clean_upi}) से भुगतान कर सकते हैं।" if clean_upi is not None else ""
        )
        if partial_req is not None:
            return (
                f"नमस्ते {customer_name} जी, {from_shop}आपका कुल बकाया ₹{formatted_total} है। "
                f"कृपया अभी ₹{partial_req} का भुगतान कर दें।{upi_hi} धन्यवाद!"
            )
        if tone == ReminderTone.FIRM:
            return (
                f"नमस्ते {customer_name} जी, {from_shop}आपका ₹{formatted_total} बकाया बाकी है। "
                f"कृपया जल्द से जल्द भुगतान करें।{upi_hi}"
            )
        return (
            f"नमस्ते {customer_name} जी, {from_shop}आपके खाते में ₹{formatted_total} बकाया है। "
            f"सुविधानुसार भुगतान कर दें।{upi_hi} धन्यवाद!"
        )

    if language == SupportedLanguage.TAMIL:
        from_shop = f"{clean_shop} சார்பாக " if clean_shop is not None else ""
        upi_ta = f" UPI மூலம் செலுத்தலாம்: {clean_upi}." if clean_upi is not None else ""
        if partial_req is not None:
            return (
                f"வணக்கம் {customer_name}, {from_shop}உங்கள் மொத்த நிலுவை ₹{formatted_total}. "
                f"தற்போது ₹{partial_req} செலுத்தவும்.{upi_ta} நன்றி!"
            )
        if tone == ReminderTone.FIRM:
            return (
                f"வணக்கம் {customer_name}, {from_shop}உங்கள் நிலுவைத் தொகை ₹{formatted_total} உள்ளது. "
                f"தயவுசெய்து விரைவில் செலுத்தவும்.{upi_ta}"
            )
        return (
            f"வணக்கம் {customer_name}, {from_shop}உங்கள் கணக்கில் ₹{formatted_total} நிலுவை உள்ளது. "
            f"வசதிக்கேற்ப செலுத்தவும்.{upi_ta} நன்றி!"
        )

    if partial_req is not None:
        return (
            f"Hello {customer_name}, a gentle reminder{shop_part} that your pending balance is "
            f"₹{formatted_total}. Please pay ₹{partial_req} at your convenience.{upi_part} Thank you!"
        )
    if tone == ReminderTone.FIRM:
        return (
            f"Hello {customer_name}, this is a reminder{shop_part} regarding your pending "
            f"balance of ₹{formatted_total}. Please settle it at your earliest convenience.{upi_part}"
        )
    return (
        f"Hello {customer_name}, a gentle reminder{shop_part} about your pending "
        f"balance of ₹{formatted_total}.{upi_part} Thank you!"
    )


def _generate_drafts_sync(*, api_key: str, prompt: str) -> _ReminderDraftBatch:
    with genai.Client(api_key=api_key) as client:
        response = client.models.generate_content(
            model=settings.GEMINI_MODEL,
            contents=[prompt],
            config=genai_types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=_ReminderDraftBatch,
                temperature=0.3,
            ),
        )
    raw_text = (response.text or "").strip()
    if not raw_text:
        return _ReminderDraftBatch()
    return _ReminderDraftBatch.model_validate_json(raw_text)


async def draft_reminder_messages(
    customers: Sequence[Customer],
    *,
    requested_amounts: Sequence[Decimal | None],
    shop_name: str | None,
    upi_id: str | None,
    language: SupportedLanguage,
    tone: ReminderTone,
) -> list[str]:
    if not customers:
        return []

    fallbacks = [
        _build_fallback_message(
            customer_name=c.name,
            amount=c.outstanding_balance,
            requested_amount=req_amt,
            shop_name=shop_name,
            upi_id=upi_id,
            language=language,
            tone=tone,
        )
        for c, req_amt in zip(customers, requested_amounts, strict=True)
    ]

    if not settings.GEMINI_API_KEY:
        return fallbacks

    lang_name = _LANGUAGE_NAMES.get(language, "English")
    payload = [
        {
            "id": str(idx),
            "customer_name": c.name,
            "total_pending_rupees": _format_amount_plain(c.outstanding_balance),
            "requested_now_rupees": (
                _format_amount_plain(req_amt) if req_amt is not None else None
            ),
        }
        for idx, (c, req_amt) in enumerate(
            zip(customers, requested_amounts, strict=True), start=1
        )
    ]
    prompt = (
        f"Write short, clear WhatsApp payment reminder messages for an Indian shopkeeper in {lang_name}.\n"
        f"Shop name: {shop_name or 'our shop'}\n"
        f"UPI ID (mention only if non-empty): {upi_id or ''}\n"
        f"Tone: {tone.value} ({'polite, warm, and respectful' if tone == ReminderTone.POLITE else 'firm and clear while still respectful'})\n"
        f"Customers JSON: {json.dumps(payload, ensure_ascii=False)}\n"
        "Rules:\n"
        "- Return one item per `id` with the ready-to-send WhatsApp message in the specified language.\n"
        "- Always mention the customer's name and exact total pending ₹ balance.\n"
        "- If `requested_now_rupees` is provided (partial/specific or full amount), politely ask them to pay ₹<requested_now_rupees>; "
        "if null, keep it open so they can pay whatever amount they can via UPI ID / QR.\n"
        "- Keep each message concise (1-3 short sentences, under 280 characters).\n"
        "- If UPI ID is non-empty, mention paying via that UPI ID or scanning the attached QR code.\n"
        "- Never invent extra dates, fees, or details not given."
    )
    try:
        drafted = await asyncio.to_thread(
            _generate_drafts_sync,
            api_key=settings.GEMINI_API_KEY,
            prompt=prompt,
        )
    except Exception as exc:
        logger.warning("Gemini reminder drafting failed, using templates: %s", exc)
        return fallbacks

    by_id: dict[str, str] = {}
    for item in drafted.items:
        msg = item.message.strip()
        if msg:
            by_id[str(item.id).strip()] = msg

    results: list[str] = []
    for idx, (c, req_amt) in enumerate(
        zip(customers, requested_amounts, strict=True), start=1
    ):
        target_amt = req_amt if req_amt is not None else c.outstanding_balance
        plain_amt = _format_amount_plain(target_amt)
        raw_digits = plain_amt.replace(",", "")
        candidate = by_id.get(str(idx))
        if candidate is not None and (
            plain_amt in candidate or raw_digits in candidate
        ):
            results.append(candidate)
        else:
            results.append(fallbacks[idx - 1])
    return results


async def list_overdue_customers(
    db: AsyncSession,
    user_id: str,
    *,
    min_amount: Decimal | None = None,
    top_n: int | None = None,
) -> list[Customer]:
    stmt = select(Customer).where(
        col(Customer.user_id) == user_id,
        col(Customer.is_archived).is_(False),
        col(Customer.outstanding_balance) > 0,
    )
    if min_amount is not None and min_amount > 0:
        stmt = stmt.where(col(Customer.outstanding_balance) >= min_amount)
    limit = top_n if top_n is not None and 1 <= top_n <= 20 else 10
    stmt = stmt.order_by(
        col(Customer.outstanding_balance).desc(),
        col(Customer.updated_at).desc(),
    ).limit(limit)
    return list((await db.execute(stmt)).scalars().all())


async def build_reminder_payload(
    db: AsyncSession,
    user_id: str,
    *,
    customers: Sequence[Customer],
    mode: VoiceReminderMode,
    tone: ReminderTone = ReminderTone.POLITE,
    amount_mode: ReminderAmountMode = ReminderAmountMode.OPEN,
    requested_amount: Decimal | None = None,
    min_amount: Decimal | None = None,
    top_n: int | None = None,
    language_override: SupportedLanguage | None = None,
) -> VoiceReminderPayload:
    user, _ = await auth_service.ensure_user_exists(db, user_id, fetch_remote=False)
    due_customers = [c for c in customers if c.outstanding_balance > 0]
    requested_amounts = [
        _resolve_requested_amount(
            c.outstanding_balance,
            amount_mode=amount_mode,
            requested_amount=requested_amount,
        )
        for c in due_customers
    ]
    language = language_override or user.preferred_language
    messages = await draft_reminder_messages(
        due_customers,
        requested_amounts=requested_amounts,
        shop_name=user.shop_name,
        upi_id=user.upi_id,
        language=language,
        tone=tone,
    )
    entries = [
        VoiceReminderCustomerEntry(
            customer=CustomerRead.model_validate(c),
            requested_amount=req_amt,
            message=msg,
        )
        for c, req_amt, msg in zip(
            due_customers, requested_amounts, messages, strict=True
        )
    ]
    return VoiceReminderPayload(
        mode=mode,
        amount_mode=amount_mode,
        tone=tone,
        min_amount=min_amount,
        top_n=top_n,
        shop_name=user.shop_name,
        upi_id=user.upi_id,
        entries=entries,
    )


async def draft_reminders_for_ids(
    db: AsyncSession,
    user_id: str,
    *,
    customer_ids: Sequence[UUID],
    tone: ReminderTone = ReminderTone.POLITE,
    amount_mode: ReminderAmountMode = ReminderAmountMode.OPEN,
    requested_amount: Decimal | None = None,
    language: SupportedLanguage | None = None,
) -> VoiceReminderPayload:
    customers: list[Customer] = []
    seen: set[UUID] = set()
    for cid in customer_ids:
        if cid in seen:
            continue
        seen.add(cid)
        customer = await customer_service.get_owned_customer(db, user_id, cid)
        customers.append(customer)
    return await build_reminder_payload(
        db,
        user_id,
        customers=customers,
        mode=VoiceReminderMode.SINGLE
        if len(customers) <= 1
        else VoiceReminderMode.FILTERED,
        tone=tone,
        amount_mode=amount_mode,
        requested_amount=requested_amount,
        language_override=language,
    )
