# Khatha Vaani — Feature Roadmap (Backend)

Implementation order: **Voice-First Vertical Slice**, built **one feature at a time**.

---

## Core Foundation (Implement First)

- [x] **1. User Preference & Onboarding Setup**
  - Extended `User` model with `preferred_language` (13 ISO 639-1 codes: `te`, `hi`, `ta`, `kn`, `ml`, `bn`, `mr`, `gu`, `pa`, `or`, `as`, `ur`, `en`), `onboarding_completed` (`bool`), and `voice_recording_consent` (`bool`).
  - Alembic migrations generated and applied for `users`, `customers`, and `transactions`.
  - Endpoints to read and update user preferences (`GET /v1/me/preferences`, `PATCH /v1/me/preferences`).

- [x] **2. Customer Profiles, Aliases & Hybrid Fuzzy Entity Resolution**
  - `Customer` SQLModel table (scoped to `user_id`, permanent UUID ID) with `name`, `aliases` (JSON list of nicknames/landmarks like `"Ramesh near temple"`), `phone`, optional `photo_file_id` (S3 `StoredFile`), `outstanding_balance` (`NUMERIC(12, 2)`), and `is_archived` (`notes` removed via Alembic migration `48dff573f2de`).
  - Two interaction modes:
    1. **Manual**: Shopkeeper searches (`GET /v1/customers?q=` with SQL `ILIKE` + RapidFuzz typo fallback), taps a result to open the profile, and updates directly using `customer_id`.
    2. **AI Voice**: Uses `party_variants` (multi-spelling/abbreviation query expansion) + `party_service.rank_party_candidates` (`rapidfuzz` `WRatio`/`partial_ratio` with business suffix folding); scores `>= 85%` resolve directly (matched if unique, else top `<= 5` candidates), while `< 85%` scores run Stage 2 Gemini candidate selection (`0`, `1`, or multiple matches).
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
  - Shared `PartyBase` / `PartyKind` (`StrEnum`), `party_service`, and `transaction_service` helpers; endpoints at `/v1/suppliers`, `/v1/supplier-transactions`, and `/v1/voice/suppliers/{supplier_id}` (plus Home `/v1/voice` supplier routing).

- [x] **6. Voice Party Creation & Context-Aware Form Fill**
  - Extended `VoiceAction` (`create_customer`, `create_supplier`, `create_party`) and `VoicePartyDetails` (`name`, `phone`, `clear_phone`, `aliases_text`) on `POST /v1/voice` to pre-fill the Customer/Supplier creation modal without saving audio.
  - Dedicated `POST /v1/voice/party` endpoint accepting `PartyKind` and current form fields (`current_name`, `current_phone`, `current_aliases`) so shopkeepers can create or selectively update individual fields (including comma-separated `aliases_text`) by voice inside an open modal.

- [x] **7. Voice Search & Cross-Party Account Enquiry**
  - Added `search_customer`, `search_supplier`, and `search_party` actions to `VoiceAction` (`src/models/voice.py`) and unified `_resolve_search_and_transactions` in `src/services/voice_service.py` across both `Customer` and `Supplier` tables.
  - Explicit question-vs-transaction disambiguation rules route search, open, and account/balance enquiries (e.g., *"How much do I pay `<supplier>`?"*, *"Laxmi rice mill ki nenu entha pay cheyyali"*, *"What is Ramesh balance?"*) to `search_party` unless `customer` or `supplier` is explicitly named, avoiding false incomplete-transaction errors.
  - Returns a single `matched` party when uniquely resolved across both tables, or `ambiguous` candidate lists (`<= 5`) when multiple customers/suppliers match.

- [x] **8. UPI Payment Requests & AI Reminder Drafting**
  - Extended `User` preferences with `shop_name` and `upi_id` (`GET` / `PATCH /v1/me/preferences`) for payment request branding.
  - Added `POST /v1/reminders/draft` (`ReminderDraftRequest` -> `VoiceReminderPayload`) and `reminder_service` (`draft_reminders_for_ids`, `list_overdue_customers`, `build_reminder_payload`, `draft_reminder_messages`) supporting `polite` and `firm` tones, `open` / `specified` / `full` amount modes, and multilingual Gemini reminder drafting using `preferred_language` (or an explicit `language` override).
  - Added `VoiceAction.PAYMENT_REQUEST` and `VoiceReminderFilter` (`min_amount`, `top_n`, `amount_mode`, `requested_amount`, `tone`) in `src/models/voice.py` and `src/services/voice_service.py` to build single-customer or filtered overdue customer reminder payloads directly from voice commands.

- [ ] **9. Immutable Ledger Corrections & Audit History**
  - Allow inspecting saved transactions and their original voice recordings (presigned S3 URLs).
  - Record corrections as linked reversal/adjustment entries (referencing `original_transaction_id` + `reason`) so the original transaction and audio remain immutable.

- [ ] **10. Wispr Flow Speech Recognition Upgrade**
  - Verify current Wispr Flow API documentation and capabilities.
  - Add Wispr Flow STT provider (real-time streaming or batch) as a dedicated transcription stage ahead of Gemini command interpretation, if desired beyond Gemini Multimodal.
