# PostgreSQL, SQLModel & Alembic Rules

Mandatory conventions for database models, schemas, queries, sessions, and migrations in `kathavaani-backend`:

## 1. Models & Schemas
- **Table Models vs. API Schemas:** Persistence models use `table=True` in `src/models/` and inherit from a shared `*Base(SQLModel)` class. API request/response schemas (`*Create`, `*Update`, `*Read`) inherit from `*Base` or `SQLModel` without `table=True`.
- **UTC Timestamps:** Always store timezone-aware UTC datetimes via `datetime.now(UTC)`.
- **Export Registration:** Re-export all `table=True` models from `src/models/__init__.py` so Alembic's `env.py` discovers every table automatically.

## 2. Query Placement, Sessions & Transactions
- **Routes vs. Services:** Straightforward single-table reads, listings, and leaf deletions live directly in API routes (`src/api/rest/`). Complex joins, multi-entity mutations, and constraint-to-domain error handling live in dedicated functions in `src/services/`.
- **AsyncSession Only:** All database access uses `sqlalchemy.ext.asyncio.AsyncSession` via `src.infrastructure.database.get_db_session`. Never mix synchronous `Session` calls.
- **Flush Discipline:** Routes and services call `db.flush()` and `db.refresh(...)` rather than `db.commit()` during request-scoped transactions; `get_db_session` commits on request success and rolls back on exception.
- **Deletion & Cleanup:** When deleting a parent/dependent entity without `ON DELETE CASCADE` (or with external resources like S3 objects), explicitly delete child records and external artifacts in `src/services/`, or nullify/detach foreign keys when domain logic requires retaining the dependent row.

## 3. Migrations
- **Important**: Never run any of these commands without permission.
- **Alembic Only:** Schema changes are tracked in `migrations/versions/` via `just db-makemigrations` and applied with `just db-migrate` (using `DATABASE_URL_UNPOOLED` when configured, falling back to `DATABASE_URL`).
- **Clean Lifespan:** Never run `SQLModel.metadata.create_all()` in production `src/main.py` lifespan.
