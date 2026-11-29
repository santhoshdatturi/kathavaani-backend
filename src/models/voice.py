from decimal import Decimal
from enum import StrEnum

from sqlmodel import SQLModel

from src.models.customer import CustomerResolutionResult
from src.models.supplier import SupplierResolutionResult
from src.models.transaction import CustomerTransactionType, SupplierTransactionType


class VoiceAction(StrEnum):
    CUSTOMER_TRANSACTION = "customer_transaction"
    SUPPLIER_TRANSACTION = "supplier_transaction"
    UNKNOWN = "unknown"


class VoiceCustomerTransactionData(SQLModel):
    type: CustomerTransactionType | None = None
    amount: Decimal | None = None


class VoiceSupplierTransactionData(SQLModel):
    type: SupplierTransactionType | None = None
    amount: Decimal | None = None


class VoiceCustomerExtraction(SQLModel):
    action: VoiceAction = VoiceAction.CUSTOMER_TRANSACTION
    transaction: VoiceCustomerTransactionData | None = None


class VoiceSupplierExtraction(SQLModel):
    action: VoiceAction = VoiceAction.SUPPLIER_TRANSACTION
    transaction: VoiceSupplierTransactionData | None = None


class VoiceExtraction(SQLModel):
    action: VoiceAction = VoiceAction.CUSTOMER_TRANSACTION
    party_query: str | None = None
    customer_transaction: VoiceCustomerTransactionData | None = None
    supplier_transaction: VoiceSupplierTransactionData | None = None


class VoiceResponse(VoiceExtraction):
    customer_resolution: CustomerResolutionResult | None = None
    supplier_resolution: SupplierResolutionResult | None = None
