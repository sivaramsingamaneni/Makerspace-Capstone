# Backend

This directory is reserved for the Makerspace V2 backend application, REST APIs, RAG pipeline, and Knowledge Graph integration.

## Planned Stack

- **Language:** Python
- **Framework:** FastAPI
- **AI & Retrieval:** Ollama, Sentence Transformers, FAISS
- **Knowledge Graph:** Neo4j Community Edition (Cypher)
- **Operational Database:** PostgreSQL

## Planned Package Layout

- `app/api/` — API route handlers
- `app/core/` — Application configuration and core utilities
- `app/models/` — Persistence and domain models
- `app/schemas/` — Request and response schemas
- `app/services/` — Business logic services
- `app/rag/` — Document processing, embeddings, FAISS indexing, and retrieval logic
- `app/knowledge_graph/` — Neo4j / Cypher graph integration

## Ownership

- **Primary Owner:** Developer 1 (Windows 11, HP Victus — Backend, Databases, Infrastructure, and AI)

## Status

FastAPI liveness/readiness foundation, SQLAlchemy 2.x setup, and Alembic configuration (`backend/alembic/`) are initialized. No ORM business models or database migrations have been created or applied yet.

## Database Migrations (Alembic — V2 Only)

Alembic is configured under `backend/alembic/` using `app.core.database.Base.metadata` and `app.core.config.get_settings().database_url`. Migrations never run automatically on FastAPI startup and include a safety check restricting execution to `makerspace_v2` (and blocking local port `5432`).

Run commands from the repository root:

```powershell
# Inspect current migration state / history
uv run --project backend alembic -c backend/alembic.ini current
uv run --project backend alembic -c backend/alembic.ini history

# Generate a new migration (after ORM models exist and are imported in env.py)
uv run --project backend alembic -c backend/alembic.ini revision --autogenerate -m "describe_change"

# Review the generated SQL offline without modifying the database
uv run --project backend alembic -c backend/alembic.ini upgrade head --sql

# Apply pending migrations explicitly
uv run --project backend alembic -c backend/alembic.ini upgrade head

# Revert the latest migration
uv run --project backend alembic -c backend/alembic.ini downgrade -1
```

## Inventory & Reservation Semantics

- Normal take-away request approval reserves quantities at the `Resource` level by incrementing `resources.reserved_qty`, without requiring a specific `ResourceAsset` to be selected.
- At checkout (allocation), individual serialized assets can be assigned; checkout decreases `reserved_qty`, increases `allocated_qty`, and transitions selected serialized assets to `status = 'allocated'`.
- `resource_assets.status = 'reserved'` is reserved strictly for explicitly held physical units.
- Onsite machine bookings do not modify `resources` inventory counters or `resource_assets.status`.
- Serialized allocations and returns (`asset_id IS NOT NULL`) represent exactly one physical unit per row (`qty = 1`).
- A return with a non-null `asset_id` must reference the exact physical asset issued in its allocation (`fk_returns_allocation_asset`).
- Asset-less returns (`asset_id IS NULL`) are for aggregate quantities (consumables or non-serialized bulk tools). Because PostgreSQL `MATCH SIMPLE` skips composite FK checks when `asset_id` is `NULL`, the return service layer must reject asset-less returns for serialized allocations.
- Take-away requests and allocations (`resource_request_items`, `resource_allocations`) cannot reference `onsite_only` resources (`usage_mode IN ('take_away', 'both')`).
- A lost asset is not a physically returned unit: return service logic must increment `resource_allocations.lost_qty` (not `returned_qty`) and must not restore `resources.on_hand_qty`.

## System Actor Strategy (Automated Inventory Movements)

- Automated operations (such as 48-hour reservation expiry sweeps) attribute `inventory_movements.actor_id` to a dedicated system user row in `users` (keeping `actor_id NOT NULL`).
- The system user account must be inactive (`is_active = false`), unable to authenticate, and provisioned via a controlled seed/bootstrap process with an unusable sentinel `password_hash`.
- Never hardcode credentials or insert production system-user rows directly in ad-hoc scripts.

## Maintenance & Post-Maintenance Inspection Service Requirements

- Maintenance creation and rescheduling must lock the relevant `resource_assets` row (`SELECT ... FOR UPDATE`) and reject overlapping active maintenance windows and overlapping active (`approved` / `checked_in`) machine bookings.
- Only a `passed` post-maintenance inspection (`inspection_outcome = 'passed'`) may restore an asset to `available` (assuming no other open damage reports or active maintenance records remain).
- Updating `resource_assets.status`, decrementing `resources.unavailable_qty`, and inserting the corresponding `maintenance_complete` `InventoryMovement` must execute atomically inside a single transaction.
- `failed` or `conditional_hold` inspections must never restore asset availability.

## Notifications & Audit Log Conventions

- **In-app only for MVP:** Notifications are stored in `notifications` for in-app display; no email, push, or external delivery services are introduced.
- **Polymorphic reference validation:** Both `notifications` (`reference_type`/`reference_id`) and `audit_logs` (`entity_type`/`entity_id`) avoid sparse multi-FK columns. The future service layer must validate that referenced records exist.
- **Explicit allowlist redaction:** Future audit services must serialize `before_data`, `after_data`, and `metadata` through an explicit field allowlist so secrets, password hashes, tokens, and unnecessary personal data are never recorded.
- **Transactional consistency:** Audit log and notification inserts must execute within the same database transaction as the originating business change.
- **Append-only enforcement:** `audit_logs` has no `updated_at` column; in a later phase, runtime database-role privileges will grant `SELECT, INSERT` only (no `UPDATE`, `DELETE`, or `TRUNCATE`).
- **Domain distinction:**
  - `inventory_movements` — quantitative stock-counter history (`*_before`/`*_after` snapshots).
  - `booking_events` — machine booking timeline (approvals, check-ins, no-shows, extensions).
  - `audit_logs` — cross-cutting operational, administrative, and security audit trail.

## Projects & Project Resource Management

- **Lead synchronization:** `projects.lead_id` is the authoritative ownership reference; project creation and lead transfers must keep the matching active `project_members` row (`role = 'lead'`, `is_active = true`) synchronized inside the same transaction.
- **Planned requirements only:** `project_resources` tracks planned resource needs (`planned_qty`) and holds no inventory stock, reservation, or allocation counters.
- **Project-linked workflows:** `resource_requests`, `resource_allocations`, and `machine_bookings` carry optional `project_id` FKs (`ON DELETE RESTRICT`). `resource_request_items`, `resource_returns`, and `inventory_movements` intentionally omit `project_id`.
- **Service-layer consistency:** For request-backed allocations, `allocation.project_id` must match `resource_request.project_id`; direct staff allocations must validate `project_id` independently. Completed or cancelled projects must not accept new requests, allocations, bookings, or planned resource edits.
- **Completion & lead deactivation rules:** Completing a project requires checking for active unreturned allocations and active (`approved`/`checked_in`) bookings. A user who is the active lead of a `proposed`/`active`/`on_hold` project must not be deactivated until ownership is transferred.
- **Reporting:** Project resource usage reports derive strictly from `project_resources`, `resource_requests`/`resource_request_items`, `resource_allocations`, `resource_returns`, `machine_bookings`, and `inventory_movements`.
