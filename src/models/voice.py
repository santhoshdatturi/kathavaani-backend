from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, Field

from src.models.customer import CustomerRead, CustomerResolutionResult
from src.models.supplier import SupplierResolutionResult
from src.models.transaction import CustomerTransactionType, SupplierTransactionType


class VoiceAction(StrEnum):
    CUSTOMER_TRANSACTION = "customer_transaction"
    SUPPLIER_TRANSACTION = "supplier_transaction"
    CREATE_CUSTOMER = "create_customer"
    CREATE_SUPPLIER = "create_supplier"
    CREATE_PARTY = "create_party"
    SEARCH_CUSTOMER = "search_customer"
    SEARCH_SUPPLIER = "search_supplier"
    SEARCH_PARTY = "search_party"
    PAYMENT_REQUEST = "payment_request"
    BATCH = "batch"
    UNKNOWN = "unknown"


class ReminderTone(StrEnum):
    POLITE = "polite"
    FIRM = "firm"


class VoiceReminderMode(StrEnum):
    SINGLE = "single"
    FILTERED = "filtered"


class ReminderAmountMode(StrEnum):
    OPEN = "open"
    SPECIFIED = "specified"
    FULL = "full"


class VoiceReminderFilter(BaseModel):
    min_amount: Decimal | None = Field(
        default=None,
        description="Minimum pending balance in rupees if filtering overdue customers (e.g. 1000), else null.",
    )
    top_n: int | None = Field(
        default=None,
        ge=1,
        le=20,
        description="Maximum number of top overdue customers requested (e.g. 3 for 'top 3'), else null.",
    )
    amount_mode: ReminderAmountMode = Field(
        default=ReminderAmountMode.OPEN,
        description=(
            "'full' ONLY when user explicitly asks for full/complete/total payment; "
            "'specified' ONLY when user specifies a partial or promised rupee amount to collect; "
            "'open' otherwise (default, so customer can pay any partial or full amount)."
        ),
    )
    requested_amount: Decimal | None = Field(
        default=None,
        description="Positive specific/promised rupee amount ONLY when amount_mode is 'specified' (e.g. 500), else null.",
    )
    tone: ReminderTone = Field(
        default=ReminderTone.POLITE,
        description="'firm' if asked for a strict/urgent reminder; 'polite' otherwise.",
    )


class VoiceReminderCustomerEntry(BaseModel):
    customer: CustomerRead
    requested_amount: Decimal | None = None
    message: str


class VoiceReminderPayload(BaseModel):
    mode: VoiceReminderMode = VoiceReminderMode.SINGLE
    amount_mode: ReminderAmountMode = ReminderAmountMode.OPEN
    tone: ReminderTone = ReminderTone.POLITE
    min_amount: Decimal | None = None
    top_n: int | None = None
    shop_name: str | None = None
    upi_id: str | None = None
    entries: list[VoiceReminderCustomerEntry] = Field(default_factory=list)


class VoicePartyDetails(BaseModel):
    name: str | None = Field(
        default=None,
        description=(
            "Full person or business name ONLY if creating a party or explicitly asked to set/change the name "
            "(e.g. 'Ramesh Kumar', 'Subbayya Ltd'). Return null if the name should not change."
        ),
    )
    phone: str | None = Field(
        default=None,
        description="Spoken phone digits ONLY if setting or changing the phone (e.g. '9876543210'), else null.",
    )
    clear_phone: bool = Field(
        default=False,
        description="True ONLY when explicitly asked to remove/clear the phone number; otherwise false.",
    )
    aliases_text: str | None = Field(
        default=None,
        description=(
            "Final comma-separated nicknames or landmarks string ONLY when the user explicitly asked to add, change, "
            "or remove landmarks/nicknames (append onto existing aliases_text if adding, update changed item if replacing, "
            "or return '' to clear). MUST be null if landmarks/nicknames were not mentioned."
        ),
    )


class VoiceCustomerTransactionData(BaseModel):
    type: CustomerTransactionType | None = Field(
        default=None,
        description=(
            "'credit_given' when adding credit/dues to the customer account; "
            "'payment_received' when the customer paid money; null if unclear."
        ),
    )
    amount: Decimal | None = Field(
        default=None,
        description="Positive numeric rupee amount (e.g. 200 or 12.50), or null if unclear.",
    )


class VoiceSupplierTransactionData(BaseModel):
    type: SupplierTransactionType | None = Field(
        default=None,
        description=(
            "'credit_received' when the shopkeeper owes the supplier for goods/stock; "
            "'payment_made' when the shopkeeper paid the supplier; null if unclear."
        ),
    )
    amount: Decimal | None = Field(
        default=None,
        description="Positive numeric rupee amount (e.g. 2000 or 150.50), or null if unclear.",
    )


class VoiceCustomerExtraction(BaseModel):
    spoken_intent: str | None = Field(
        default=None,
        exclude=True,
        description=(
            "Short English summary of what the speaker wants and whether money ALREADY moved (completed) "
            "or is being requested/collected via QR, message, or reminder (not yet paid)."
        ),
    )
    action: VoiceAction = Field(
        default=VoiceAction.UNKNOWN,
        description=(
            "'payment_request' when asking to send a QR, payment link, message, WhatsApp, or reminder, OR when the "
            "customer wants/promised/intends to pay (not yet completed); "
            "'customer_transaction' ONLY when credit or payment ALREADY happened; "
            "'unknown' if unintelligible or unrelated."
        ),
    )
    transaction: VoiceCustomerTransactionData | None = Field(
        default=None,
        description="Populate ONLY when action is 'customer_transaction'.",
    )
    reminder_filter: VoiceReminderFilter | None = Field(
        default=None,
        description="Populate ONLY when action is 'payment_request'.",
    )
    reminder: VoiceReminderPayload | None = Field(
        default=None,
        description="Leave null during extraction; populated server-side when action is 'payment_request'.",
    )
    error_message: str | None = Field(
        default=None,
        description=(
            "Short clear message to ask the user to repeat ONLY when action is 'unknown' "
            "(e.g. 'Could not understand the amount or type. Please speak clearly again.'). Null otherwise."
        ),
    )


class VoiceSupplierExtraction(BaseModel):
    action: VoiceAction = Field(
        default=VoiceAction.UNKNOWN,
        description="'supplier_transaction' if recording supplier credit or payment; 'unknown' if unintelligible or unrelated.",
    )
    transaction: VoiceSupplierTransactionData | None = Field(
        default=None,
        description="Extracted supplier transaction details when action is 'supplier_transaction'.",
    )
    error_message: str | None = Field(
        default=None,
        description=(
            "Short clear message to ask the user to repeat ONLY when action is 'unknown' "
            "(e.g. 'Could not understand the amount or type. Please speak clearly again.'). Null otherwise."
        ),
    )


class VoicePartyExtraction(BaseModel):
    action: VoiceAction = Field(
        default=VoiceAction.UNKNOWN,
        description="'create_party' if at least one field was asked to be set/changed/removed; 'unknown' otherwise.",
    )
    party_details: VoicePartyDetails | None = Field(
        default=None,
        description="Form fields to update when action is 'create_party'; null if unknown.",
    )
    error_message: str | None = Field(
        default=None,
        description="Short message asking user to repeat ONLY when action is 'unknown'. Null otherwise.",
    )


class VoiceBatchExtractionItem(BaseModel):
    action: VoiceAction = Field(
        default=VoiceAction.UNKNOWN,
        description=(
            "Transaction action for this item inside a multi-entry dictation. "
            "All items in a batch MUST use the same party type: either 'customer_transaction' OR 'supplier_transaction'. "
            "DEFAULT TO 'customer_transaction' unless the speaker explicitly mentions a supplier/vendor/wholesaler/mill."
        ),
    )
    party_variants: list[str] = Field(
        default_factory=list,
        description=(
            "Spoken customer or supplier reference(s) for database matching. "
            "Put primary exact spoken name/alias/phone first, followed by up to 4 likely "
            "Indian phonetic spelling variants (e.g. ['Santosh', 'Santhosh'])."
        ),
    )
    customer_transaction: VoiceCustomerTransactionData | None = Field(
        default=None,
        description="Populate ONLY when item action is 'customer_transaction', otherwise null.",
    )
    supplier_transaction: VoiceSupplierTransactionData | None = Field(
        default=None,
        description="Populate ONLY when item action is 'supplier_transaction', otherwise null.",
    )


class VoiceExtraction(BaseModel):
    spoken_intent: str | None = Field(
        default=None,
        exclude=True,
        description=(
            "Short English summary of the speaker's intent and tense: completed transaction, "
            "requesting payment / sending QR or message, account enquiry/search, or adding a party."
        ),
    )
    action: VoiceAction = Field(
        default=VoiceAction.UNKNOWN,
        description=(
            "'payment_request' when collecting/requesting payment or sending a QR, message, WhatsApp, or reminder "
            "(including when a customer wants/intends/promised to pay—never classify future/wanted payments as transactions); "
            "'search_party' / 'search_customer' / 'search_supplier' for balance questions or finding/opening an account; "
            "'create_customer' / 'create_supplier' / 'create_party' when adding a new party; "
            "'customer_transaction' / 'supplier_transaction' ONLY for a single COMPLETED credit or payment event; "
            "'batch' ONLY for 2+ completed transactions in one recording; "
            "'unknown' if unintelligible or incomplete."
        ),
    )
    party_variants: list[str] = Field(
        default_factory=list,
        description=(
            "Spoken customer or supplier reference(s) for database matching when recording a transaction, searching, or requesting payment. "
            "Put the primary exact spoken name, alias, or phone number first, followed by up to 4 likely "
            "Indian phonetic spelling variants, spoken aliases, phone number forms, or business suffix "
            "abbreviations/expansions (e.g. ['Subbaiah Limited', 'Subbayya Ltd', 'Subbaiah Ltd']). "
            "Empty list for party creation, filtered overdue payment_request, 'batch', or 'unknown'."
        ),
    )
    customer_transaction: VoiceCustomerTransactionData | None = Field(
        default=None,
        description="Populate ONLY when action is 'customer_transaction', otherwise null.",
    )
    supplier_transaction: VoiceSupplierTransactionData | None = Field(
        default=None,
        description="Populate ONLY when action is 'supplier_transaction', otherwise null.",
    )
    party_details: VoicePartyDetails | None = Field(
        default=None,
        description=(
            "Populate ONLY when action is 'create_customer', 'create_supplier', or 'create_party', "
            "otherwise null."
        ),
    )
    batch_items: list[VoiceBatchExtractionItem] = Field(
        default_factory=list,
        description=(
            "Populate ONLY when action is 'batch' (2 or more customer_transaction items OR 2 or more supplier_transaction items, up to 10 items). "
            "Empty list for all single-command actions."
        ),
    )
    reminder_filter: VoiceReminderFilter | None = Field(
        default=None,
        description="Populate ONLY when action is 'payment_request'; otherwise null.",
    )
    error_message: str | None = Field(
        default=None,
        description=(
            "Short user-facing message ONLY when action is 'unknown', explaining clearly what was missing or unclear "
            "and asking the shopkeeper to say it again clearly. Null otherwise."
        ),
    )


class VoiceCandidateSelection(BaseModel):
    selected_ids: list[str] = Field(
        default_factory=list,
        description=(
            "Short ID strings (e.g. '1', '2') copied from the provided candidates list. "
            "Pick 1 ID for an unambiguous single match; pick multiple IDs (up to 5, best first) if multiple candidates "
            "share the spoken name/prefix or are plausibly matching for the user to confirm; return [] ONLY if none are plausibly related."
        ),
    )


class VoiceBatchItem(BaseModel):
    action: VoiceAction
    party_query: str | None = None
    customer_transaction: VoiceCustomerTransactionData | None = None
    supplier_transaction: VoiceSupplierTransactionData | None = None
    customer_resolution: CustomerResolutionResult | None = None
    supplier_resolution: SupplierResolutionResult | None = None


class VoiceResponse(BaseModel):
    action: VoiceAction = VoiceAction.UNKNOWN
    party_query: str | None = None
    customer_transaction: VoiceCustomerTransactionData | None = None
    supplier_transaction: VoiceSupplierTransactionData | None = None
    customer_resolution: CustomerResolutionResult | None = None
    supplier_resolution: SupplierResolutionResult | None = None
    party_details: VoicePartyDetails | None = None
    batch_items: list[VoiceBatchItem] = Field(default_factory=list)
    reminder: VoiceReminderPayload | None = None
    error_message: str | None = None
