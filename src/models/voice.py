from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, Field

from src.models.customer import CustomerResolutionResult
from src.models.supplier import SupplierResolutionResult
from src.models.transaction import CustomerTransactionType, SupplierTransactionType


class VoiceAction(StrEnum):
    CUSTOMER_TRANSACTION = "customer_transaction"
    SUPPLIER_TRANSACTION = "supplier_transaction"
    UNKNOWN = "unknown"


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
    action: VoiceAction = Field(
        default=VoiceAction.UNKNOWN,
        description="'customer_transaction' if recording credit or payment; 'unknown' if unintelligible or unrelated.",
    )
    transaction: VoiceCustomerTransactionData | None = Field(
        default=None,
        description="Extracted customer transaction details when action is 'customer_transaction'.",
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


class VoiceExtraction(BaseModel):
    action: VoiceAction = Field(
        default=VoiceAction.UNKNOWN,
        description=(
            "'supplier_transaction' ONLY when clearly recording a supplier/wholesaler/vendor credit or payment; "
            "'customer_transaction' ONLY when clearly recording a customer's credit or payment; "
            "'unknown' if unintelligible, ambiguous between customer vs supplier, or not a ledger command. "
            "Never default or guess."
        ),
    )
    party_variants: list[str] = Field(
        default_factory=list,
        description=(
            "Spoken customer or supplier reference(s) for database matching. "
            "Put the primary exact spoken name, alias, or phone number first, followed by up to 4 likely "
            "Indian phonetic spelling variants, spoken aliases, phone number forms, or business suffix "
            "abbreviations/expansions (e.g. ['Subbaiah Limited', 'Subbayya Ltd', 'Subbaiah Ltd']). "
            "Preserve names without translating. Empty list if none mentioned or action is 'unknown'."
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
    error_message: str | None = Field(
        default=None,
        description=(
            "Short user-facing message ONLY when action is 'unknown', explaining clearly what was missing or unclear "
            "and asking the shopkeeper to say it again clearly (e.g. 'Please clearly say whether this is a customer or "
            "supplier transaction, along with the name and amount.'). Null otherwise."
        ),
    )


class VoiceCandidateSelection(BaseModel):
    selected_ids: list[str] = Field(
        default_factory=list,
        description=(
            "Short ID strings (e.g. '1', '2') copied from the provided candidates list. "
            "Pick 1 ID for a clear match; pick multiple IDs (up to 5, best first) if any candidates are plausible "
            "for the user to confirm; return [] ONLY if none are plausibly related."
        ),
    )


class VoiceResponse(BaseModel):
    action: VoiceAction = VoiceAction.UNKNOWN
    party_query: str | None = None
    customer_transaction: VoiceCustomerTransactionData | None = None
    supplier_transaction: VoiceSupplierTransactionData | None = None
    customer_resolution: CustomerResolutionResult | None = None
    supplier_resolution: SupplierResolutionResult | None = None
    error_message: str | None = None
