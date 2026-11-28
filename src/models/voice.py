from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel

from src.models.customer import EntityResolutionResult
from src.models.transaction import TransactionType


class VoiceAction(StrEnum):
    TRANSACTION = "transaction"
    UNKNOWN = "unknown"


class VoiceTransactionData(BaseModel):
    type: TransactionType | None = None
    amount: Decimal | None = None


class VoiceCustomerExtraction(BaseModel):
    action: VoiceAction = VoiceAction.TRANSACTION
    transaction: VoiceTransactionData | None = None


class VoiceExtraction(VoiceCustomerExtraction):
    customer_query: str | None = None


class VoiceResponse(VoiceExtraction):
    resolution: EntityResolutionResult
