# Khatha Vaani Backend

Async FastAPI REST API powering **Khatha Vaani** — managing shopkeeper accounts, customer/supplier ledgers, double-sided transactions, multilingual AI voice command extraction, payment reminder drafting, and S3 media storage.

## Tech Stack

- **Framework**: Python 3.12+, FastAPI (`fastapi[standard]`), Pydantic Settings
- **Database & Migrations**: PostgreSQL (`asyncpg`), SQLModel, Alembic
- **Authentication & Webhooks**: Clerk (`clerk-backend-api`, `pyjwt[crypto]`, `svix`)
- **AI & Matching**: Google Gemini (`google-genai`, default `gemini-2.5-flash`), `rapidfuzz`
- **Storage**: AWS S3 (`aioboto3`) for voice recordings and party photos
- **Tooling**: `uv`, `ruff` (lint & format), `ty` (typecheck), `pytest` / `pytest-asyncio` / `aiosqlite` (plus optional `justfile` recipes)

## Project Structure

```text
kathavaani-backend/
├── src/
│   ├── api/               # FastAPI router wiring, error handlers, and REST endpoints (rest/)
│   ├── core/              # Settings and core configuration
│   ├── infrastructure/    # External clients/providers (Gemini, S3, DB)
│   ├── models/            # SQLModel entities & request/response schemas
│   ├── services/          # Business logic (auth, parties, transactions, voice, reminders, storage)
│   └── main.py            # FastAPI app factory, CORS, lifespan hooks, and /health
├── tests/                 # Async pytest suite
├── .dockerignore
├── .env.example
├── alembic.ini
├── Dockerfile
├── justfile               # Optional task runner shortcuts
└── pyproject.toml
```

## API Overview

Base endpoints at `/` and `/health` (Swagger at `/docs`, ReDoc at `/redoc`), plus versioned routes under `API_V1_STR` (default `/v1`):

| Prefix | Purpose |
|---|---|
| `/v1/auth` | Dev/local/test session sync (`POST /session`, active in non-prod envs) |
| `/v1/me` | Shopkeeper onboarding, language, shop/UPI, and recording consent preferences (`GET` / `PATCH /preferences`) |
| `/v1/dashboard` | Summary balances and daily cashflow analytics (`GET /`) |
| `/v1/customers` | Customer CRUD, fuzzy search, party resolution, and alias management |
| `/v1/suppliers` | Supplier CRUD, fuzzy search, party resolution, and alias management |
| `/v1/transactions` | Customer/supplier credit & payment entries and combined ledger history |
| `/v1/voice` | Voice audio parsing for batch entries, party creation, and party-scoped entries |
| `/v1/reminders` | Multilingual payment reminder drafting (`POST /draft`) |
| `/v1/files` | S3 uploads, presigned download URLs, listing, and deletion |
| `/v1/webhooks` | Clerk user webhooks and S3 cleanup webhook handlers |

## Setup & Run

Run all commands from the root of `kathavaani-backend`:

1. Sync dependencies using `uv`:

   ```bash
   uv sync
   ```

2. Create `.env` from `.env.example`:

   ```bash
   # macOS / Linux / PowerShell
   cp .env.example .env

   # Windows Command Prompt (cmd.exe)
   copy .env.example .env
   ```

   Configure your environment variables in `.env`:

   | Group | Variables |
   |---|---|
   | **App** | `ENV`, `DEBUG`, `API_V1_STR`, `CORS_ORIGINS` |
   | **Database** | `DATABASE_URL`, `DATABASE_URL_UNPOOLED` (for Alembic migrations) |
   | **Clerk Auth** | `CLERK_SECRET_KEY`, `CLERK_PUBLISHABLE_KEY`, `CLERK_JWT_KEY`, `CLERK_AUTHORIZED_PARTIES`, `CLERK_WEBHOOK_SIGNING_SECRET` |
   | **AWS S3** | `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_REGION`, `AWS_S3_BUCKET_NAME`, `AWS_S3_ENDPOINT_URL`, `CLEANUP_WEBHOOK_SECRET` |
   | **Google Gemini** | `GEMINI_API_KEY`, `GEMINI_MODEL` |

3. Apply database migrations:

   ```bash
   uv run alembic upgrade head
   ```

4. Start the local FastAPI dev server with auto-reload (pass `--host 0.0.0.0` to expose on LAN):

   ```bash
   uv run fastapi dev
   ```

## Common Commands

Run from the root of `kathavaani-backend` (all dev tools are installed via `uv sync`):

```bash
# Database migrations (Alembic)
uv run alembic revision --autogenerate -m "describe_change"
uv run alembic upgrade head
uv run alembic downgrade -1
uv run alembic history
uv run alembic current

# Lint, format, typecheck, and tests
uv run ruff format .
uv run ruff check --fix .
uv run ruff check .
uv run ruff format --check .
uv run ty check --error-on-warning
uv run pytest
```

> If you have [`just`](https://github.com/casey/just) installed separately, equivalent shortcuts (`just dev`, `just db-migrate`, `just lint`, `just format`, `just typecheck`, `just test`, `just clean`) are defined in `justfile`.

## Run with Docker

Run from the root of `kathavaani-backend` (exposes port `8000`, health check at `/health`):

```bash
# Build production image
docker build -t kathavaani-backend .

# Apply migrations (optional one-off) and start the API server
docker run --rm --env-file .env kathavaani-backend alembic upgrade head
docker run --rm -p 8000:8000 --env-file .env kathavaani-backend
```

> Note: Dev dependencies (including `aiosqlite`) are omitted from the production image. If `DATABASE_URL` is unset or not PostgreSQL, the server still starts, logs the initialization error, and returns `503` on database-backed endpoints until configured.
