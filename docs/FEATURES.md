# Khatha Vaani — Feature Roadmap (Backend)

Implementation order: **Voice-First Vertical Slice**, built **one feature at a time**.

---

## Core Foundation (Implement First)

- [x] **1. User Preference & Onboarding Setup**
  - Extend `User` model with `preferred_language` (13 ISO 639-1 codes: `te`, `hi`, `ta`, `kn`, `ml`, `bn`, `mr`, `gu`, `pa`, `or`, `as`, `ur`, `en`), `onboarding_completed` (`bool`), and `voice_recording_consent` (`bool`).
  - Alembic migration for new `users` columns (pending permission to run).
  - Endpoints to read and update user preferences (`GET /v1/me/preferences`, `PATCH /v1/me/preferences`).

- [x] **2. Customer Profiles, Aliases & Deterministic Entity Resolution**
  - `Customer` SQLModel table (scoped to `user_id`, permanent UUID ID) with `name`, `aliases` (JSON list of nicknames/landmarks like `"Ramesh near temple"`), `phone`, `notes`, optional `photo_file_id` (S3 `File`), `outstanding_balance` (`NUMERIC(12, 2)`), and `is_archived`.
  - Two interaction modes:
    1. **Manual**: Shopkeeper searches (`GET /v1/customers?q=`), taps a result to open the profile, and updates directly using `customer_id`.
    2. **AI Voice**: AI uses `POST /v1/customers/resolve` to match by `name`, `aliases`, or `phone`; if multiple match, returns candidates for the shopkeeper to select.
  - Endpoint/helper to learn new aliases when a shopkeeper disambiguates a duplicate name.

- [x] **3. Manual Customer Transactions & Audio Note**
  - `Transaction` SQLModel table (scoped to `user_id` & `customer_id`) with `type` (`credit_given`, `payment_received`), `amount` (`NUMERIC(12, 2)`), `note`, optional `audio_file_id` (S3 `StoredFile`), `idempotency_key` (unique per user), and `balance_after`.
  - Endpoints (`POST /v1/transactions`, `GET /v1/transactions`) that atomically update `Customer.outstanding_balance`, prevent duplicate submissions via `idempotency_key`, and activate attached `audio_file_id`.

- [ ] **4. Gemini Multimodal Voice Pipeline & Confirm-Before-Save**
  - Verify current Gemini API SDK/model capabilities and configure `GEMINI_API_KEY` following `OPTIONAL_SECRETS_RULES.md`.
  - Gemini Multimodal service: accepts audio + `preferred_language` -> transcribes speech (auto-detecting all 13 languages & code-switching), extracts structured intent (`create_customer`, `add_credit`, `record_payment`, `query_balance`, `supplier_credit`), extracts customer/supplier references & amount, flags uncertain/ambiguous fields, and generates a concise confirmation message in `preferred_language`.
  - Two-step confirm-before-save voice flow (never save when customer, amount, or type is ambiguous).

---

## Later Features (Implement After Core Vertical Slice)

- [ ] **5. Supplier Records & Credit Balances**
  - `Supplier` and `SupplierTransaction` models (kept strictly separate from customer dues).
  - Support commands like "I owe the rice supplier 2,000 rupees" and supplier payment/balance queries.

- [ ] **6. Immutable Ledger Corrections & Audit History**
  - Allow inspecting saved transactions and their original voice recordings (presigned S3 URLs).
  - Record corrections as linked reversal/adjustment entries (referencing `original_transaction_id` + `reason`) so the original transaction and audio remain immutable.

- [ ] **7. Demo Mode & Sample Data**
  - Seed/provide sample customers, suppliers, and transactions for testing, strictly isolated from real user records (`is_demo` flag or dedicated demo scope).

- [ ] **8. Wispr Flow Speech Recognition Upgrade**
  - Verify current Wispr Flow API documentation and capabilities.
  - Add Wispr Flow STT provider (real-time streaming or batch) as a dedicated transcription stage ahead of Gemini command interpretation, if desired beyond Gemini Multimodal.
