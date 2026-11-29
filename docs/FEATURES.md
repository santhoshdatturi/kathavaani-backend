# Khatha Vaani — Feature Roadmap (Backend)

Implementation order: **Voice-First Vertical Slice**, built **one feature at a time**.

---

## Core Foundation (Implement First)

- [x] **1. User Preference & Onboarding Setup**
  - Extended `User` model with `preferred_language` (13 ISO 639-1 codes: `te`, `hi`, `ta`, `kn`, `ml`, `bn`, `mr`, `gu`, `pa`, `or`, `as`, `ur`, `en`), `onboarding_completed` (`bool`), and `voice_recording_consent` (`bool`).
  - Alembic migrations generated and applied for `users`, `customers`, and `transactions`.
  - Endpoints to read and update user preferences (`GET /v1/me/preferences`, `PATCH /v1/me/preferences`).

- [x] **2. Customer Profiles, Aliases & Deterministic Entity Resolution**
  - `Customer` SQLModel table (scoped to `user_id`, permanent UUID ID) with `name`, `aliases` (JSON list of nicknames/landmarks like `"Ramesh near temple"`), `phone`, `notes`, optional `photo_file_id` (S3 `StoredFile`), `outstanding_balance` (`NUMERIC(12, 2)`), and `is_archived`.
  - Two interaction modes:
    1. **Manual**: Shopkeeper searches (`GET /v1/customers?q=`), taps a result to open the profile, and updates directly using `customer_id`.
    2. **AI Voice**: AI uses `POST /v1/customers/resolve` (or `POST /v1/voice`) to match by `name`, `aliases`, or `phone`; if multiple match, returns candidates for the shopkeeper to select.
  - Endpoint/helper to learn new aliases (`POST /v1/customers/{customer_id}/aliases`) and centralized `storage_service.activate_owned_file` for S3 photo/audio activation.

- [x] **3. Manual Customer Transactions & Audio Note**
  - `Transaction` SQLModel table (scoped to `user_id` & `customer_id`) with `type` (`credit_given`, `payment_received`), `amount` (`NUMERIC(12, 2)`), `note`, optional `audio_file_id` (S3 `StoredFile`), `idempotency_key` (unique per user), and `balance_after`.
  - Endpoints (`POST /v1/transactions`, `GET /v1/transactions`) that atomically update `Customer.outstanding_balance`, prevent duplicate submissions via `idempotency_key`, and activate attached `audio_file_id`.

- [x] **4. Generalized Voice Domain (Gemini Multimodal & Confirm-Before-Save)**
  - Configured `google-genai` SDK directly (`GEMINI_API_KEY`, `GEMINI_MODEL=gemini-2.5-flash`) following `OPTIONAL_SECRETS_RULES.md` (zero-secret boot, `503` + server log when unset).
  - Dedicated Pydantic `BaseModel` schemas (`src/models/voice.py`): `VoiceAction` (`transaction`, `unknown`), `VoiceTransactionData` (`type`, `amount`), `VoiceCustomerExtraction`, `VoiceExtraction` (with top-level `customer_query`), and `VoiceResponse` (with deterministic `resolution`).
  - Generalized `generate_structured_from_audio[TModel: BaseModel]` helper in `src/services/voice_service.py` supporting all 13 languages and code-switching.
  - Dedicated voice router (`src/api/rest/voice.py`): `POST /v1/voice` (extracts `customer_query` + `transaction` and runs `customer_service.resolve_customer`) and `POST /v1/voice/{customer_id}` (customer-scoped extraction).

---

## Later Features (Implement After Core Vertical Slice)

- [x] **5. Supplier Records & Credit Balances**
  - Symmetric `Supplier` (`suppliers`) and `SupplierTransaction` (`supplier_transactions`) models alongside `Customer` and `CustomerTransaction` (`customer_transactions`), kept strictly separate from customer dues.
  - Shared `PartyBase` / `party_service` and `transaction_service` helpers; endpoints at `/v1/suppliers`, `/v1/supplier-transactions`, and `/v1/voice/suppliers/{supplier_id}` (plus Home `/v1/voice` supplier routing).

- [ ] **6. Immutable Ledger Corrections & Audit History**
  - Allow inspecting saved transactions and their original voice recordings (presigned S3 URLs).
  - Record corrections as linked reversal/adjustment entries (referencing `original_transaction_id` + `reason`) so the original transaction and audio remain immutable.

- [ ] **7. Demo Mode & Sample Data**
  - Seed/provide sample customers, suppliers, and transactions for testing, strictly isolated from real user records (`is_demo` flag or dedicated demo scope).

- [ ] **8. Wispr Flow Speech Recognition Upgrade**
  - Verify current Wispr Flow API documentation and capabilities.
  - Add Wispr Flow STT provider (real-time streaming or batch) as a dedicated transcription stage ahead of Gemini command interpretation, if desired beyond Gemini Multimodal.
