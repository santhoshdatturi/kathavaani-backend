# Optional Secrets & Graceful Degradation Rules

Mandatory conventions for running `kathavaani-backend` with or without external service secrets (e.g., for local development and hackathons):

## 1. Zero-Secret Boot
- The application must boot and serve `/`, `/health`, and any non-external endpoints with default configuration even when external service keys (`CLERK_*`, `AWS_*`, `CLEANUP_WEBHOOK_SECRET`, etc.) are unset.
- Never fail FastAPI startup (`lifespan`) because an optional external integration secret is missing.

## 2. Explicit Server-Side Logging for Missing Keys
- When a route or service is invoked that requires an unconfigured secret, log a clear server-side warning/error naming the exact missing configuration key (e.g., `CLERK_SECRET_KEY`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `CLERK_WEBHOOK_SIGNING_SECRET`, `CLEANUP_WEBHOOK_SECRET`).
- Never suppress missing-key failures silently.

## 3. Safe Client Responses (`503 Service Unavailable`)
- Return `503` via `DependencyUnavailable` or `AuthenticationServiceUnavailable` (mapped in `src/api/error_handlers.py`) with a service-specific safe message (such as `"Authentication service unavailable."` or `"File storage is temporarily unavailable."`).
- Never include secret names, env var names, or internal configuration state in HTTP responses.
