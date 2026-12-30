# Makerspace V2 — Consolidated Frontend Integration Handoff (for Saketh)

> **Status:** `RELEASE CANDIDATE FOR INDEPENDENT REVIEW — NOT FINAL API FREEZE.`
> **Phase 4.8.4D.3A Documentation Reconciliation Notice (uncommitted local doc-only update):** Release candidate commit `a0dd116cf48b2fa365a94227c1ce4f5df046a600` is pushed to `origin/feature/phase-4-inventory-backend` (PR #5 open, unmerged). This working tree adds narrow **F8/F9/F10** documentation reconciliations only — no backend runtime, CORS, or security enforcement changes were made, and **joint Inventory API freeze is NOT declared**. Live frontend operations remain **disabled pending frontend F9 correction, joint revision-specific acceptance, and freeze sign-off**.

**Repository:** `https://github.com/sivaramsingamaneni/Makerspace-Capstone.git`
**Backend Branch:** `feature/phase-4-inventory-backend` (PR #5 unmerged)
**Backend HEAD:** `093de0c1818da8c9198bce31e5f6e19b111a8f35` **+ uncommitted working tree**
**API Base Prefix:** `/api/v1`
**Isolated Integration Environment (Option B):** `http://127.0.0.1:8000/api/v1` (frontend origin `http://127.0.0.1:3000`, cookie `ms_integration_session`, DB `127.0.0.1:5434/makerspace_v2_integration`, dataset `makerspace-v2-local-integration`)
**Total Registered Backend Endpoints:** **114 endpoints across 17 FastAPI routers** (**28** in the inventory router + **86** across earlier/shared routers, including **8** related routes referenced by inventory UI/reconciliation)
**Database Schema Revision:** `d5e2a8c1f409` (29 public base tables: 28 application tables + `alembic_version`)
**Canonical Permissions:** **27** dot-separated RBAC permission codes (`backend/app/core/permissions.py`)
**Detailed Historical Verification Evidence:** See `docs/handoff/phase-4-inventory-source-verification.md` (not duplicated here).

---

## Document Organization

- **Part I (Sections 1–14):** Standalone **Inventory API Integration Reference** covering Phase 4–4.8.2E (W03, W04, W05, W10, W11, W13, W14, W16, W18). All superseded Phase 4 inventory contract details from earlier handoff drafts have been replaced here.
- **Part II:** Preserved still-valid integration reference for earlier backend phases (Health, Auth, Users/RBAC, Projects, Requests, Allocations/Returns, Bookings, Damage Reports, Maintenance, Notifications, Audit Logs, Reports, Documents/RAG, Operational Intelligence, Unified AI Assistant), updated for the **114-endpoint** total, **27** canonical permissions, and inclusive replenishment clarification.

> **Illustrative examples notice:** Every JSON request/response snippet in this document is an **illustrative example** derived directly from actual Pydantic schemas, route handlers, and service logic using realistic placeholder UUIDs (e.g., `11111111-1111-4111-8111-111111111111`). They are **not** live runtime captures from this documentation task.

---

# Part I — Inventory API Integration Reference (Standalone)

## 1. Baseline and Status

| Item | Current Value / Status |
| --- | --- |
| Backend branch | `feature/phase-4-inventory-backend` |
| Backend HEAD commit | `093de0c1818da8c9198bce31e5f6e19b111a8f35` |
| Working tree status | **Uncommitted local changes present** (Phase 4.8.3N.2A.3 working tree: `42` modified tracked files, `25` untracked files [`21` prior + `4` portable fixture package files], `0` staged changes, `67` total; final committed backend SHA remains pending controlled commit) |
| Remote availability | **Not on `origin/develop`.** PR #5 (`feature/phase-4-inventory-backend` → `develop`) remains **unmerged**, and the uncommitted working tree is **not pushed** to `origin/feature/phase-4-inventory-backend` |
| API prefix | `/api/v1` |
| Schema revision | `d5e2a8c1f409` (parent chain: `b6da89723292` → `9a9a7e530518` → `c4d19f2e8a10` → `d5e2a8c1f409`) |
| Automated test DB target | `127.0.0.1:5433` / `makerspace_v2_test` (`makerspace_v2_test_user`, `makerspace_v2_test_runtime`) |
| Integration DB target (Option B) | `127.0.0.1:5434` / `makerspace_v2_integration` (`makerspace_v2_integration_user`, `makerspace_v2_integration_runtime`, dataset `makerspace-v2-local-integration`) |
| Technical acceptance | Targeted Inventory remediation (4.8.3D/I/K-A/K-B/L-A/L-B.1b/L-B.2b/L-C), isolated integration environment (M.3A–M.3C.2), bounded corrections N1-01/N1-02/N1-03 (N.1A/N.1B), and portable fixture runner independent offline + Windows live acceptance (N.2A.1B, N.2A.2A–C) passed. See categorized evidence below (no inflated sums across overlapping runs). |
| Joint approval / API freeze | **Pending** (final API freeze, live Saketh frontend acceptance, full backend regression, and PR #5 approval remain open) |
| Open native reliability items | **R01** (Windows FAISS DLL init failure `0xc0000008`), **R02** (Windows `os.replace()` pointer access denied) — unrelated to inventory HTTP endpoints |

### Reported Historical Verification Record (Phase 4.8.2E)

The following are **reported historical results** from Phase 4.8.2E recorded in `docs/handoff/phase-4-inventory-source-verification.md` (Section "Phase 4.8.2E consolidated runtime verification"). **No tests, database connections, or builds were re-executed during Phase 4.8.3, 4.8.3B, or 4.8.3E.**

- **PostgreSQL integration:** `19/19` suites passed, `90/90` pytest cases (`0` failed, `0` skipped), including `12/12` nested W14 advisory-lock concurrency races and `2/2` asset uniqueness races (`asset_tag`, `serial_number`).
- **Focused DB-independent unit regression:** `163/163` cases passed (`0` failed, `0` skipped).
- **Combined Phase 4.8.2E pytest total:** `253/253` passed.
- **Database safety gates:** `20/20` read-only checks passed (revision `d5e2a8c1f409`, 29 public base tables, 28 application tables empty after runs, append-only `SELECT, INSERT` only on `inventory_movements` and `idempotency_records`).
- **Static checks (Phase 4.8.2E):** Backend-wide Ruff clean, AST/duplicate-test checks clean, `git diff --check` exit `0`.
- **Production changes during Phase 4.8.2E:** None (test-only additions).

### Reported Phase 4.8.3D Revision Validation & Parsing Precedence (Separate, Overlapping Run)

Recorded in `docs/handoff/phase-4-inventory-source-verification.md` (Section "Phase 4.8.3D revision validation and parsing precedence"). **Six sequential guarded unit runs with dotenv and PostgreSQL access blocked (`0` DB access):**

| Files under `tests/backend/` | Collected & Passed | Pytest Time | Exit |
| --- | ---: | ---: | ---: |
| `test_inventory_revision_validation.py` *(new)* | **57** | 8.64 s | 0 |
| `test_phase_4_2_idempotency.py`, `test_inventory_http_idempotency.py` | 39 | 3.94 s | 0 |
| `test_inventory_outcome_recovery.py` | 23 | 5.69 s | 0 |
| `test_inventory_error_codes.py` | 27 | 4.39 s | 0 |
| `test_inventory_numeric_bounds.py` | 41 | 4.97 s | 0 |
| `test_security_hardening.py` | 5 | 3.06 s | 0 |

- **Phase 4.8.3D total:** **57** new revision-validation & precedence cases + **135** existing focused regression cases = **`192/192` passes** (backend-wide Ruff and `git diff --check` passed).
- **Do NOT add `192 + 253` as `445` distinct tests** — the two runs overlap heavily across existing unit suites.
- **Note:** Targeted PostgreSQL verification of the Phase 4.8.3D revision correction subsequently passed in **Phase 4.8.3I** (summarized below).

### Categorized Accepted Verification Summary (Phase 4.8.3H–M.3C.2 — Distinct Layers, Do Not Sum)

Detailed logs and per-case breakdowns live in `docs/handoff/phase-4-inventory-source-verification.md`. No tests, servers, or database commands were executed during Phase 4.8.3N or 4.8.3N.2A.3.

| Verification Layer | Phase(s) | Reported Evidence (Not Aggregated Across Overlapping Runs) |
| --- | --- | --- |
| Offline unit tests | 4.8.2E, 4.8.3D, M.3A.1 | 4.8.2E focused unit `163/163`; 4.8.3D six sequential guarded runs `192/192` (overlapping); M.3A.1 `51/51` safeguard (`test_integration_target_config.py`) + `91/91` compatibility. |
| PostgreSQL integration tests | 4.8.2E, 4.8.3I, 4.8.3L-A, 4.8.3L-B.1b, 4.8.3L-C | 4.8.2E `19/19` suites / `90/90` cases; 4.8.3I `4/4` revision acceptance (`test_postgres_phase_4_2.py`, `25` nested invalid/stale/replay scenarios); 4.8.3L-A aggregate non-consumable policy (`124` nested matrix scenarios) & historical recovery (`24` replays); 4.8.3L-B.1b `11/11` lifecycle & attribution; 4.8.3L-C `7/7` (`4` privileges + `1` student browse + `2` audit/ledger separation). |
| Deterministic concurrency probes | 4.8.3L-B.2b | `32/32` across `3` suites (`25 + 2 + 5`), including `8` parametrized deadlock probes with zero `SQLSTATE 40P01` and exact notification checks. |
| Live integration DB acceptance | M.3B.1, M.3B.2 | Option B PG `15.18` provisioned (`d5e2a8c1f409`); `29/29` exact ACL matrix; `5/5` append-only denials (`42501`); `23/23` operational checks; private `btree_gist` booking exclusion probes (`23P01` with runtime `USAGE=False`). |
| Actual startup rejections | M.3B.3 | `8/8` live CLI subprocess refusal checks (missing target, missing `APP_DB_TARGET`, incomplete creds, ambient `PG*`/`DATABASE_URL`/`POSTGRES_PASSWORD` override, wrong port `5433`, owner-as-runtime creds, wrong password, concurrent `operator.lock`). |
| Fault-injected identity / revision checks | M.3B.3 | `2/2` controlled in-process fault injections (owner revision mismatch and runtime lifespan identity mismatch): both raised `IntegrationError` with `engine_disposed=True`. |
| Actual browser security checks | M.3B.3 | Real headless Google Chrome CDP over `http://127.0.0.1:8000/api/v1` and `http://127.0.0.1:3000`: `HttpOnly` `ms_integration_session`, W11 `Cache-Control: no-store`, CSRF `403`, CORS block on `127.0.0.1:3001`, clean logout (`401`). |
| Persistent fixture mutations | M.3C.2 | **`34` original approved HTTP mutations** (`34/34` committed once via `int-admin`, `0` SQL business writes, `0` duplicate business effects). |
| Verification-only W10 replays | M.3C.2 | **`6` exact replays** covering all `5` operations (`stock_receipt`, `stock_adjustment`, `physical_count` changed, `physical_count` zero-diff, `asset_register`, `asset_retire`): all `200`, `replayed=true`, exact original snapshot match, zero row/rev/audit deltas. |
| W11 outcome read checks | M.3C.2 | **`9` read checks** (all `Cache-Control: no-store`): `6` `committed` exact matches, `1` never-used key `unknown` (all 4 fields `null`), `1` `int-reader` `403 PERMISSION_DENIED`, `1` authorized wrong-target `409 IDEMPOTENCY_KEY_REUSED` with no data leak. |
| Restart persistence | M.3B.3, M.3C.2 | Guarded stop → `operator.lock` released → restart without reseeding: auth session persisted (`int-reader` in M.3B.3; `int-admin` in M.3C.2), PLA (`10.125`/rev `"3"`), retired `asset_lsr_2`, and W11 `asset_retire` `committed` outcome remained identical. |
| Bounded corrections N1-01/N1-02/N1-03 | N.1A, N.1B | Independent N.1B acceptance passed: **`310/310`** guarded offline tests (`78` Group A + `158` Group B + `74` Group C; do **not** add overlapping N.1A offline runs), **`15/15`** new PostgreSQL acceptance cases (including **`8`** deterministic N1-01 concurrency races with verified `pg_blocking_pids`/ungranted `pg_locks`), **`13/13`** adjacent PostgreSQL regression cases (`6 + 5 + 1 + 1`), and **`6/6`** read-only safety gates (`28/28` test app tables empty at `d5e2a8c1f409`). Zero P0/P1/P2 defects; persistent integration dataset untouched. |
| Portable fixture package (offline & Windows live) | N.2A.1B, N.2A.2A–C | **N.2A.1B offline:** `9/9` `N2A1` findings closed, zero P0/P1/P2, `4` nonblocking P3 notes; `96` passed / `1` native hardlink skipped (`97` collected, `0` failed); independent probes `87/88` passed + `1` genuine P3 metadata note (`P3-1`); `34/34` request schemas & `10/10` response models matched. **N.2A.2C Windows live (separate temp PG 15.18 cluster, restored original verified):** `plan` `VALID`, first `run` `34` executed / `0` skipped (`18` W11, `20` aliases), repeat `run` `0` executed / `34` skipped (`0` Inventory `POST`s, `18` W11), `verify --verify-student` exit `0` (`full_journal_backed`, `18` W11, `34` audits, student `8`/`4`), independent P3-2 student allowlist check passed, exact ACLs & lock released, `16` unrelated tables empty. Offline fault-injection and live successful-run evidence remain distinct; macOS/POSIX unverified. |

*(Nonblocking P3 observations recorded in N.1B: Python-side timeouts in N1-01 race tests without explicit SQL `lock_timeout`/`statement_timeout`; harmless second `db.rollback()` via `_map_cat_err()` on `IDEMPOTENCY_KEY_REUSED` mismatch inside `_recover_inventory_retry()`; pre-existing `ruff format --check` differences in `workflows.py:144` and `assets.py:79,129` outside N.1A edits.)*

*(M.3C.2 scratch-runner note: the initial `execute_m3c2.py` run committed all `34/34` original mutations and stopped cleanly when its post-mutation check queried `public.alembic_version` over the least-privilege runtime role (`InsufficientPrivilege`, confirming runtime isolation). `verify_m3c2_part2.py` resumed strictly from the committed private journal without re-dispatching any original mutation.)*

### OpenAPI Snapshot Status & Frontend Reference Context (as reported by Saketh)

- **Historical offline OpenAPI snapshot (Phase 4.8.3H — NOT final frozen snapshot):** `3.1.0`, SHA-256 `d7932a68a3e86877a7ab6db6a288c28f5d5dbc8c0e683e1fa452a62be926884c` (`399,330` bytes, `99` paths, `146` component schemas, `114` operations), generated offline outside Git with zero DB/network/FAISS/env reads. Because working-tree changes remain uncommitted and API freeze is pending, it is **historical verification evidence**, not the final committed revision-specific snapshot. Known schema-expressiveness limitations requiring frontend contract overlays (`5` P2, `2` P3 in §4.8.3H): W11 `Idempotency-Key` header schema (`required: false` / `array[string] | null`), defaulted/nullable fields omitted from OpenAPI `required`, unpatterned `Decimal`/`expected_revision` inputs, absent `securitySchemes`/non-`422` errors, plain-string response enums, `201`-only default on replayable mutations, and nullable-but-ignored optional PATCH fields. No new frozen snapshot was generated in Phase 4.8.3N.
- **Saketh Inventory frontend reference commit:** **`b632a7ad060059dff1f48b0c7f5ac3368e7bf15e`** (`592` reported Vitest tests plus lint, typecheck, production build, Chromium and WebKit recovery checks). **These frontend checks were NOT re-executed here**, and live frontend operations remain **disabled** until joint revision-specific acceptance. (Supersedes earlier Step 43 `475`-test reference as historical milestone context.)

### Independent Inspection and Acceptance Traceability

Phase 4.8.3F independently inspected the correction, source and test assertions and reconciled the recorded results. It added no runtime execution. Section 14 maps `A01–A19` and the five deferred or scoped `INV` requirements to their authoritative specifications, available evidence and outstanding acceptance actions.

---

## 2. Complete Inventory & Related Endpoint Registry

> **No invented aliases or metrics endpoints:** There is **no** `/inventory/metrics`, **no** `/inventory/physical-count` (singular — the route is plural `/physical-counts`), **no** `/inventory/categories/{id}/delete`, and **no** audit reconciliation write endpoint.
> **Permission shorthand:** `R` = `inventory.read`, `M` = `inventory.manage`, `B` = `inventory.browse`. These are **flat, independent** permissions (`M` does **not** imply `R`, and neither implies `B`).
> **Header shorthand:** `CSRF` = `X-CSRF-Token` + `Origin` allowlist check when `Origin` is present (`require_csrf`; missing `Origin` is permitted for compatible non-browser clients and never bypasses auth, CSRF, or permissions). `K` = single `Idempotency-Key` header (1–128 chars, or legacy body `idempotency_key` on mutations; header-only on outcome recovery).
> **Revision column:** “Optional, nullable” applies to receipts and adjustments. “Required, non-null” applies to physical counts.

### 2.1 Inventory Router (`backend/app/api/inventory.py` — **28 endpoints**, prefix `/api/v1/inventory`)

| # | Method | Exact Path | Auth / Perms | Headers | Query / Path Params | Request Schema | Response Schema (Success) | Key Errors (`code`) | Page | Idemp. | Rev. |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `GET` | `/api/v1/inventory/catalog/resources` | Session + `B` | — | `limit` (1–100, def 20), `offset` (>=0), `resource_type?`, `category_id?`, `in_stock_only` (def `false`), `q?` (<=150, name only) | — | `200 CatalogResourceListResponse` | `401`, `403` (`PERMISSION_DENIED`), `422` (`VALIDATION_ERROR`) | Yes | No | — |
| 2 | `GET` | `/api/v1/inventory/catalog/resources/{resource_id}` | Session + `B` | — | path `resource_id: UUID` | — | `200 CatalogResourceResponse` | `401`, `403`, `404` (missing or inactive), `422` | No | No | — |
| 3 | `GET` | `/api/v1/inventory/catalog/categories` | Session + `B` | — | `limit` (1–100), `offset` (>=0), `parent_id?`, `root_only` (def `false`), `q?` (<=100, name/slug) | — | `200 CatalogCategoryListResponse` | `401`, `403`, `422` | Yes | No | — |
| 4 | `GET` | `/api/v1/inventory/resources` | Session + `R` | — | `limit`, `offset`, `resource_type?`, `usage_mode?`, `requires_approval?`, `is_active?`, `category_id?`, `low_stock_only`, `out_of_stock_only`, `stock_status?`, `location?`, `min_available_qty?`, `max_available_qty?`, `q?`, `sort_by` (def `name`), `sort_order` (def `asc`) | — | `200 InventoryResourceListResponse` | `401`, `403`, `422` (`VALIDATION_ERROR`) | Yes | No | Returned |
| 5 | `POST` | `/api/v1/inventory/resources` | Session + `R+M` | `CSRF` | — | `CreateResourcePayload` | `201 InventoryResourceResponse` | `401`, `403`, `404`, `409` (`DUPLICATE_IDENTIFIER`, `LIFECYCLE_CONFLICT`), `422` | No | No | Returns `"0"` |
| 6 | `GET` | `/api/v1/inventory/resources/{resource_id}` | Session + `R` | — | path `resource_id: UUID` | — | `200 InventoryResourceResponse` | `401`, `403`, `404`, `422` | No | No | Returned |
| 7 | `PATCH` | `/api/v1/inventory/resources/{resource_id}` | Session + `R+M` | `CSRF` | path `resource_id: UUID` | `UpdateResourcePayload` | `200 InventoryResourceResponse` | `401`, `403`, `404`, `409` (`DUPLICATE_IDENTIFIER`, `LIFECYCLE_CONFLICT`, `UNIT_IMMUTABLE`), `422` | No | No | Returned |
| 8 | `POST` | `/api/v1/inventory/resources/{resource_id}/reactivate` | Session + `R+M` | `CSRF` | path `resource_id: UUID` | `ReactivatePayload` | `200 InventoryResourceResponse` | `401`, `403`, `404`, `409` (`LIFECYCLE_CONFLICT`), `422` | No | No | Unchanged |
| 9 | `POST` | `/api/v1/inventory/resources/{resource_id}/deactivate` | Session + `R+M` | `CSRF` | path `resource_id: UUID` | *(none)* | `200 InventoryResourceResponse` | `401`, `403`, `404`, `422` | No | No | Unchanged |
| 10 | `POST` | `/api/v1/inventory/resources/{resource_id}/receipts` | Session + `R+M` | `CSRF` + `K` | path `resource_id: UUID` | `StockReceiptPayload` | `201` (new) / `200` (replay) `StockOperationResponse` | `401`, `403`, `404`, `409` (`INACTIVE_RESOURCE`, `STALE_INVENTORY_REVISION`, `IDEMPOTENCY_KEY_REUSED`, `LEGACY_RECONCILIATION_REQUIRED`, `INSUFFICIENT_STOCK`), `422` | No | **Yes** (`stock_receipt`) | Optional, nullable |
| 11 | `POST` | `/api/v1/inventory/resources/{resource_id}/adjustments` | Session + `R+M` | `CSRF` + `K` | path `resource_id: UUID` | `StockAdjustmentPayload` | `201` (new) / `200` (replay) `StockOperationResponse` | `401`, `403`, `404`, `409` (`INACTIVE_RESOURCE` for `consumable_adjustment`, `STALE_INVENTORY_REVISION`, `IDEMPOTENCY_KEY_REUSED`, `LEGACY_RECONCILIATION_REQUIRED`, `INSUFFICIENT_STOCK`), `422` | No | **Yes** (`stock_adjustment`) | Optional, nullable |
| 12 | `POST` | `/api/v1/inventory/resources/{resource_id}/physical-counts` | Session + `R+M` | `CSRF` + `K` | path `resource_id: UUID` | `PhysicalCountPayload` | `201` (adjusted) / `200` (zero-diff or replay) `PhysicalCountResponse` | `401`, `403`, `404`, `409` (`STALE_INVENTORY_REVISION`, `IDEMPOTENCY_KEY_REUSED`, `LEGACY_RECONCILIATION_REQUIRED`, `INSUFFICIENT_STOCK`), `422` | No | **Yes** (`physical_count`) | **Required, non-null** |
| 13 | `GET` | `/api/v1/inventory/movements` | Session + `R` | — | `limit`, `offset`, `resource_id?`, `asset_id?`, `movement_type?`, `actor_id?`, `from_time?`, `to_time?`, `reference_type?`, `reference_id?`, `q?` | — | `200 InventoryMovementListResponse` | `401`, `403`, `422` (`VALIDATION_ERROR`) | Yes | No | — |
| 14 | `GET` | `/api/v1/inventory/assets` | Session + `R` | — | `limit`, `offset`, `resource_id?`, `status?`, `condition?`, `category_id?`, `is_bookable?`, `usage_mode?`, `q?`, `sort_by` (def `asset_tag`), `sort_order` (def `asc`) | — | `200 InventoryAssetListResponse` | `401`, `403`, `422` | Yes | No | — |
| 15 | `GET` | `/api/v1/inventory/assets/{asset_id}` | Session + `R` | — | path `asset_id: UUID` | — | `200 InventoryAssetResponse` *(no `notes`)* | `401`, `403`, `404`, `422` | No | No | — |
| 16 | `GET` | `/api/v1/inventory/assets/{asset_id}/admin` | Session + `R+M` | — | path `asset_id: UUID` | — | `200 InventoryAssetAdminDetailResponse` *(incl. `notes`)* | `401`, `403`, `404`, `422` | No | No | — |
| 17 | `GET` | `/api/v1/inventory/resources/{resource_id}/assets` | Session + `R` | — | path `resource_id: UUID`; query `limit`, `offset`, `status?`, `is_bookable?` | — | `200 InventoryAssetListResponse` | `401`, `403`, `404`, `422` | Yes | No | — |
| 18 | `POST` | `/api/v1/inventory/resources/{resource_id}/assets` | Session + `R+M` | `CSRF` + `K` | path `resource_id: UUID` | `CreateAssetPayload` | `201` (new) / `200` (replay) `AssetOperationResponse` | `401`, `403`, `404`, `409` (`INACTIVE_RESOURCE`, `DUPLICATE_IDENTIFIER`, `IDEMPOTENCY_KEY_REUSED`, `LEGACY_RECONCILIATION_REQUIRED`), `422` | No | **Yes** (`asset_register`) | — |
| 19 | `PATCH` | `/api/v1/inventory/assets/{asset_id}` | Session + `R+M` | `CSRF` | path `asset_id: UUID` | `UpdateAssetPayload` | `200 InventoryAssetResponse` *(no `notes`)* | `401`, `403`, `404`, `409` (`DUPLICATE_IDENTIFIER`, `LIFECYCLE_CONFLICT`), `422` | No | No | — |
| 20 | `POST` | `/api/v1/inventory/assets/{asset_id}/retire` | Session + `R+M` | `CSRF` + `K` | path `asset_id: UUID` | `RetireAssetPayload` | `200` (new or replay) `AssetOperationResponse` | `401`, `403`, `404`, `409` (`LIFECYCLE_CONFLICT`, `IDEMPOTENCY_KEY_REUSED`, `LEGACY_RECONCILIATION_REQUIRED`, `INSUFFICIENT_STOCK`), `422` | No | **Yes** (`asset_retire`) | — |
| 21 | `GET` | `/api/v1/inventory/operations/{operation}/outcome` | Session + `R+M` | **`Idempotency-Key`** *(required, single header)* | path `operation: str`; query `target_id: UUID` *(required)* | — | `200 OperationOutcomeResponse` (`Cache-Control: no-store`) | `401`, `403`, `409` (`IDEMPOTENCY_KEY_REUSED`), `422` (`VALIDATION_ERROR`) | No | Lookup | — |
| 22 | `GET` | `/api/v1/inventory/categories` | Session + `R` | — | `limit`, `offset`, `is_active?`, `parent_id?`, `root_only` (def `false`), `q?` (<=100, name/slug) | — | `200 CategoryListResponse` | `401`, `403`, `422` | Yes | No | — |
| 23 | `GET` | `/api/v1/inventory/categories/{category_id}` | Session + `R` | — | path `category_id: UUID` | — | `200 CategoryResponse` | `401`, `403`, `404`, `422` | No | No | — |
| 24 | `POST` | `/api/v1/inventory/categories` | Session + `R+M` | `CSRF` | — | `CreateCategoryPayload` | `201 CategoryResponse` | `401`, `403`, `404`, `409` (`DUPLICATE_IDENTIFIER`, `CATEGORY_DEPENDENCY`, `LIFECYCLE_CONFLICT`), `422` | No | No | — |
| 25 | `PATCH` | `/api/v1/inventory/categories/{category_id}` | Session + `R+M` | `CSRF` | path `category_id: UUID` | `UpdateCategoryPayload` | `200 CategoryResponse` | `401`, `403`, `404`, `409` (`DUPLICATE_IDENTIFIER`), `422` | No | No | — |
| 26 | `PATCH` | `/api/v1/inventory/categories/{category_id}/parent` | Session + `R+M` | `CSRF` | path `category_id: UUID` | `SetCategoryParentPayload` | `200 CategoryResponse` | `401`, `403`, `404`, `409` (`CATEGORY_DEPENDENCY`), `422` (`CATEGORY_CYCLE`, `VALIDATION_ERROR`) | No | No | — |
| 27 | `POST` | `/api/v1/inventory/categories/{category_id}/reactivate` | Session + `R+M` | `CSRF` | path `category_id: UUID` | `ReactivatePayload` | `200 CategoryResponse` | `401`, `403`, `404`, `409` (`CATEGORY_DEPENDENCY`, `LIFECYCLE_CONFLICT`), `422` | No | No | — |
| 28 | `POST` | `/api/v1/inventory/categories/{category_id}/deactivate` | Session + `R+M` | `CSRF` | path `category_id: UUID` | *(none)* | `200 CategoryResponse` | `401`, `403`, `404`, `409` (`CATEGORY_DEPENDENCY`), `422` | No | No | — |

### 2.2 Related Non-Inventory Routes Used by Inventory UI / Reconciliation (**8 endpoints**, outside inventory router)

> **Important:** W04 `code` fields apply **only** under `/api/v1/inventory` and `/api/v1/inventory/*` (`backend/app/api/deps.py:24-27`, `backend/app/application.py:115-142`). These 8 routes return standard FastAPI `{"detail": ...}` responses without W04 `code`.

| # | Method | Exact Path | Source File | Permission | Headers | Query / Request | Response | Page | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `GET` | `/api/v1/bookings/bookable-assets` | `backend/app/api/bookings.py:72` | `bookings.create` | — | `limit` (1–100), `offset` (>=0), `resource_id?` | `200 BookableAssetListResponse` | Yes | Active, bookable, `available`, operational condition only; returns `location`, no `notes` |
| 2 | `GET` | `/api/v1/reports/dashboard` | `backend/app/api/reports.py:34` | `reports.read` | — | `upcoming_hours` (1–720, def 48) | `200 DashboardSummaryResponse` | No | **Exclusive** `low_stock_count` (`avail > 0 AND avail <= threshold`) and `out_of_stock_count` (`avail <= 0`) |
| 3 | `GET` | `/api/v1/reports/low-stock` | `backend/app/api/reports.py:140` | `reports.read` | — | `limit` (1–100), `offset` (>=0) | `200 LowStockListResponse` | Yes | **Inclusive** replenishment (`avail <= threshold`); includes `0` available |
| 4 | `GET` | `/api/v1/intelligence/consumables/stock` | `backend/app/api/intelligence.py:76` | `reports.read` | — | `low_stock_only` (def `false`), `limit` (1–100, def 20), `offset` (>=0) | `200 ConsumableStockResponse` | Yes | **Inclusive** replenishment (`avail <= threshold`) for active `consumable` resources; `low_stock_total` ignores `low_stock_only`/pagination |
| 5 | `GET` | `/api/v1/intelligence/consumables/depletion` | `backend/app/api/intelligence.py:98` | `reports.read` | — | `start_date?`, `end_date?` (<=366 days), `limit` (1–50, def 10) | `200 ConsumableDepletionResponse` | No | `consumable_issue` movements in `[start_date, end_date)` |
| 6 | `GET` | `/api/v1/intelligence/utilization` | `backend/app/api/intelligence.py:126` | `reports.read` | — | `resource_type?`, `limit` (1–100, def 20), `offset` (>=0) | `200 ResourceUtilizationResponse` | Yes | Point-in-time commitments + `asset_status_counts` |
| 7 | `POST` | `/api/v1/intelligence/ask` | `backend/app/api/intelligence.py:175` | `reports.read` | `CSRF` | `IntelligenceAskRequest {question (1–1000)}` | `200 IntelligenceAskResponse` (`503` if Ollama unavailable/busy) | No | Uses inclusive replenishment for restocking questions; numbers always come from PostgreSQL |
| 8 | `GET` | `/api/v1/audit-logs` | `backend/app/api/audit.py:21` | `audit.read` | — | `limit` (1–100), `offset` (>=0), `actor_id?`, `action?`, `entity_type?`, `entity_id?`, `from_time?`, `to_time?` | `200 AuditLogListResponse` | Yes | Read-only; **no `q` text search, no `reason` filter, no `correlation_id` filter** |

Remaining non-inventory endpoints (**78 routes**, e.g. Health, Auth, Users/RBAC, Projects, Requests, Allocations/Returns, remaining Bookings, Damage, Maintenance, Notifications, Documents/RAG, remaining Intelligence, Assistant) are documented in **Part II**.

*(Exact counts: `28` inventory + `8` related + `78` other = **`114`** total endpoints.)*

### 2.3 Exact Inventory Query Constraints & Validation Behavior (`backend/app/api/inventory.py`)

> **Unvalidated equality filters vs. explicitly validated values:** Equality filters (`resource_type`, `usage_mode`, `status`, `condition`) are **not** allowlist-checked against enums — an unknown string within `max_length` applies SQL equality and returns `items: []`, `total: 0` (`200`), **not** `422`. By contrast, `sort_by`, `sort_order`, `movement_type`, and `stock_status` are explicitly validated. Unsupported values return `422 VALIDATION_ERROR`. For `stock_status`, a blank value within the query length limit is ignored.

| Endpoint | Query Param | Constraints (AST-verified) | Validation Mode |
| --- | --- | --- | --- |
| `GET /catalog/resources` | `limit`, `offset`, `resource_type`, `category_id`, `in_stock_only`, `q` | `limit` `1–100` (def `20`); `offset` `>=0` (def `0`); `resource_type` `max_length=20`; `category_id` `UUID`; `in_stock_only` `bool` (def `false`); `q` `max_length=150` | `resource_type`: SQL equality (no enum `422`). `q`: escaped `ILIKE` (`name` only). |
| `GET /catalog/categories` | `limit`, `offset`, `parent_id`, `root_only`, `q` | `limit` `1–100`; `offset` `>=0`; `parent_id` `UUID`; `root_only` `bool` (def `false`); `q` `max_length=100` | `q`: escaped `ILIKE` (`name`, `slug`). |
| `GET /resources` | `limit`, `offset`, `resource_type`, `usage_mode`, `requires_approval`, `is_active`, `category_id`, `low_stock_only`, `out_of_stock_only`, `stock_status`, `location`, `min_available_qty`, `max_available_qty`, `q`, `sort_by`, `sort_order` | `limit` `1–100`; `offset` `>=0`; `resource_type` `max_length=20`; `usage_mode` `max_length=20`; `stock_status` `max_length=20`; `location` `max_length=150`; `min_available_qty` and `max_available_qty` optional decimal bounds (default `null`); `q` `max_length=150`; `sort_by` `max_length=30` (def `'name'`); `sort_order` `max_length=4` (def `'asc'`) | `resource_type`, `usage_mode`: SQL equality (no enum `422`). `stock_status`: trimmed, with empty or whitespace-only values ignored after the length check. Unsupported nonblank statuses and unsupported `sort_by` or `sort_order` return `422 VALIDATION_ERROR`. Bounds are inclusive (`available_qty >= min`, `available_qty <= max`). `min > max` returns `422 VALIDATION_ERROR`. |
| `GET /movements` | `limit`, `offset`, `resource_id`, `asset_id`, `movement_type`, `actor_id`, `from_time`, `to_time`, `reference_type`, `reference_id`, `q` | `limit` `1–100`; `offset` `>=0`; `movement_type` `max_length=40`; `reference_type` `max_length=50`; `q` `max_length=150`; UUIDs on ID params; tz-aware ISO `datetime` on `from_time`/`to_time` | **`movement_type`**, tz-awareness, `from_time <= to_time`, and paired `reference_type`/`reference_id`: validated (`422 VALIDATION_ERROR`). |
| `GET /assets` | `limit`, `offset`, `resource_id`, `status`, `condition`, `category_id`, `is_bookable`, `usage_mode`, `q`, `sort_by`, `sort_order` | `limit` `1–100`; `offset` `>=0`; `status` *(alias from `asset_status`)* `max_length=25`; `condition` `max_length=25`; `usage_mode` `max_length=20`; `q` `max_length=150`; `sort_by` `max_length=25` (def `'asset_tag'`); `sort_order` `max_length=4` (def `'asc'`) | `status`, `condition`, `usage_mode`: SQL equality (no enum `422`). **`sort_by`, `sort_order`**: validated (`422 VALIDATION_ERROR`). |
| `GET /resources/{resource_id}/assets` | `limit`, `offset`, `status`, `is_bookable` | `limit` `1–100`; `offset` `>=0`; `status` `max_length=25`; `is_bookable` `bool` | `status`: SQL equality (no enum `422`). |
| `GET /operations/{operation}/outcome` | `target_id` | `target_id` `UUID` (required query param; no default) | Missing/invalid UUID: `422 VALIDATION_ERROR` array + FastAPI `Cache-Control: no-store`. |
| `GET /categories` | `limit`, `offset`, `is_active`, `parent_id`, `root_only`, `q` | `limit` `1–100`; `offset` `>=0`; `is_active` `bool`; `parent_id` `UUID`; `root_only` `bool` (def `false`); `q` `max_length=100` | `q`: escaped `ILIKE` (`name`, `slug`). |

Resource query bounds and blank status handling come from the route declaration and resource service (`backend/app/api/inventory.py:289–305` and `backend/app/services/resources.py:173–178, 209–229`). Historical offline OpenAPI snapshot Phase 4.8.3H (`d7932a68...`) is non-final; a committed revision-specific snapshot remains pending.

---

## 3. Categories, Catalog & Student Catalog Projection

Source files: `backend/app/schemas/workflows.py:200-260, 429-522`, `backend/app/services/categories.py`, `backend/app/services/resources.py`, `backend/app/api/inventory.py:176-500, 1501-1699`.

### 3.1 Enums & Defaults (`backend/app/models/catalog.py:28-40`)

| Enum | Allowed Values | Default on Create | Mutability |
| --- | --- | --- | --- |
| `resource_type` | `"asset"`, `"reusable_tool"`, `"consumable"` | *(required)* | **Immutable** after creation (not in `UpdateResourcePayload`) |
| `usage_mode` | `"take_away"`, `"onsite_only"`, `"both"` | `"take_away"` | **Immutable** after creation; `"consumable"` **must** use `"take_away"` |
| `requires_approval` | `boolean` | `true` | Mutable via `PATCH /resources/{id}` |
| `is_active` | `boolean` | `true` | Changed only via `/deactivate` or `/reactivate` |
| `unit_of_measure` | `string` (1–30 chars trimmed) | `"unit"` | Mutable **only while zero `inventory_movements` exist** for the resource (`409 UNIT_IMMUTABLE`) |
| `stock_status` *(query)* | `"in_stock"`, `"low_stock"`, `"out_of_stock"` | *(none)* | Filter only — see Section 5.4 |
| `Category.slug` | lowercase `^[a-z0-9]+(?:-[a-z0-9]+)*$` (1–120 chars, unique) | *(required)* | Trimmed and lowercased server-side |

### 3.2 Category Schemas

> **Schema column convention (applies to all §3–§5 tables):**
> - **Request tables:** `Required` means the request body must contain the key. `Nullable` means the schema accepts an explicit JSON `null`. `Default` is the Pydantic model value when a key is omitted. Python `None` is shown as `null` in these tables. PATCH services use supplied-field information to distinguish omission from an explicit `null`.
> - **Response tables:** `Key Present` describes what a successful response emits. A model field can have a default and still be emitted on every successful response.
> - **Generated OpenAPI requiredness:** The input and output schema `required` lists are separate from runtime handler checks and successful response key presence. The Phase 4.8.3H offline OpenAPI snapshot (`d7932a68...`) is historical verification evidence; a final committed revision-specific snapshot remains pending. These tables reflect the models and handlers in source (`backend/app/schemas/workflows.py`, `backend/app/api/inventory.py`).

**`CategoryResponse`** (`workflows.py:458-468`):

| Field | JSON Type | Key Present | Nullable | Notes |
| --- | --- | --- | --- | --- |
| `id` | `string` (UUID) | Always | No | Primary key |
| `name` | `string` | Always | No | 1–100 chars |
| `slug` | `string` | Always | No | Unique lowercase hyphenated slug, 1–120 chars |
| `description` | `string \| null` | Always *(model default `null`)* | Yes | Trimmed; blank becomes `null` |
| `parent_id` | `string \| null` | Always *(model default `null`)* | Yes | Self-FK to `categories.id` |
| `is_active` | `boolean` | Always | No | Soft-deactivation flag |
| `created_at` | `string` (ISO-8601 UTC) | Always | No | Server timestamp |
| `updated_at` | `string` (ISO-8601 UTC) | Always | No | Server timestamp |

**`CreateCategoryPayload` / `UpdateCategoryPayload` / `SetCategoryParentPayload` / `ReactivatePayload`** (all `extra="forbid"`):

| Payload | Field | JSON Type | Required | Nullable | Default | Omitted PATCH | Explicit `null` |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Create | `name` | `string` (1–100) | Yes | No | — | — | `422 VALIDATION_ERROR` |
| Create | `slug` | `string` (1–120, regex) | Yes | No | — | — | `422 VALIDATION_ERROR` |
| Create | `description` | `string \| null` (<=2000) | No | Yes | `null` | — | Stored as `null` |
| Create | `parent_id` | `string \| null` (UUID) | No | Yes | `null` | — | Root category |
| Update | `name` | `string` (1–100) | No | Yes in schema | `null` | Preserved | Ignored (preserves existing value) |
| Update | `slug` | `string` (1–120, regex) | No | Yes in schema | `null` | Preserved | Ignored (preserves existing value) |
| Update | `description` | `string \| null` (<=2000) | No | Yes | `null` | Preserved | **Clears to `null`** |
| SetParent | `parent_id` | `string \| null` (UUID) | No | Yes | `null` | Sets `null` (moves to root) | Moves to root |
| Reactivate | `reason` | `string` (1–2000, nonblank) | Yes | No | — | — | `422 VALIDATION_ERROR` |

*Note:* `POST /api/v1/inventory/categories/{category_id}/deactivate` takes **no request body**.

**Category hierarchy & lifecycle rules (`backend/app/services/categories.py`, `backend/app/services/category_lock.py`):**
- **Advisory lock scope (`category_lock.py:12-18`):** Single transaction-scoped PostgreSQL advisory lock `pg_advisory_xact_lock(hashtext('makerspace_category_hierarchy'))` (no-op on non-PostgreSQL dialects), acquired **before** category or resource row locks in `CategoryService.create_category` *(only when `parent_id` is not `None`)*, `deactivate_category`, `reactivate_category`, `set_parent`, and `ResourceService.create_resource`, `update_resource` *(only when `category_id` is not `None`)*, and `reactivate_resource`. It is **not** acquired in `CategoryService.update_category()` or `ResourceService.deactivate_resource()`.
- **Proposed vs. pre-existing corrupt cycles:**
  - **Proposed cycle** during `PATCH /api/v1/inventory/categories/{category_id}/parent` (`categories.py:384-398`): self-parenting or a target ancestor chain leading back to `category_id` → **`422 CATEGORY_CYCLE`**.
  - **Pre-existing corrupt cycle** discovered while walking ancestors during `create_category`, `create_resource`, `update_resource` (moving `category_id`), `reactivate_resource`, or `reactivate_category` (`category_lock.py:36-41`, `categories.py:326-331`) → **`409 LIFECYCLE_CONFLICT`**.
- **Create / SetParent:** Parent and **all ancestors** must exist (`404`) and be active (`409 CATEGORY_DEPENDENCY`).
- **Deactivate:** Idempotent if already inactive. Blocked with `409 CATEGORY_DEPENDENCY` if **any active child category** or **any active resource** depends on it. Never hard-deletes or cascades.
- **Reactivate:** Idempotent if already active. Requires nonblank `reason` (stored in top-level `AuditLog.reason`). Walks **all ancestors**: inactive ancestor → `409 CATEGORY_DEPENDENCY`; corrupt cycle → `409 LIFECYCLE_CONFLICT`; missing ancestor → `404`. Never cascades to children or resources.

**Category filters, sort & pagination (`GET /api/v1/inventory/categories`):**
- Filters: `is_active`, `root_only` (when `true`, ignores `parent_id`), `parent_id`, `q` (escaped case-insensitive `ILIKE` on `name` **and** `slug`). All active filters combine with SQL `AND`.
- Sort: Fixed `name ASC, id ASC`.
- Pagination: `limit` (`1–100`, default `20`), `offset` (`>= 0`, default `0`). Response returns `{ items, total, limit, offset }`, where `total` is the exact filtered count across all pages.

### 3.3 Admin Resource Schemas

**`InventoryResourceResponse`** (`workflows.py:200-220` — W03 tightened non-null fields; `Key Present` = always emitted on successful response):

| Field | JSON Type | Key Present | Nullable | Notes |
| --- | --- | --- | --- | --- |
| `id` | `string` (UUID) | Always | No | Primary key |
| `category_id` | `string` (UUID) | Always | No | FK to `categories.id` |
| `name` | `string` | Always | No | 1–150 chars |
| `sku` | `string` | **Always** | **No** | Unique, 1–64 chars |
| `description` | `string \| null` | Always *(default `null`)* | Yes | Optional text |
| `resource_type` | `string` | Always | No | `"asset" \| "reusable_tool" \| "consumable"` |
| `usage_mode` | `string` | Always | No | `"take_away" \| "onsite_only" \| "both"` |
| `unit_of_measure` | `string` | Always | No | 1–30 chars |
| `location` | `string \| null` | Always *(default `null`)* | Yes | Internal storage location |
| `on_hand_qty` | `string` (decimal) | Always | No | `NUMERIC(14,3)` exact string (e.g. `"10.000"`) |
| `reserved_qty` | `string` (decimal) | Always | No | Pool-reserved, not yet checked out |
| `allocated_qty` | `string` (decimal) | Always | No | Currently checked out (physically outside) |
| `unavailable_qty` | `string` (decimal) | Always | No | Damaged / under maintenance |
| `available_qty` | `string` (decimal) | Always | No | Derived: `on_hand_qty - reserved_qty - unavailable_qty` |
| `low_stock_threshold` | `string` (decimal) | **Always** | **No** | `>= 0`; `"0.000"` valid |
| `inventory_revision` | `string` (digits) | Always *(default `"0"`)* | No | `BIGINT`-backed decimal string (e.g. `"0"`, `"42"`) — **do not parse as JS `Number`** |
| `requires_approval` | `boolean` | Always *(default `true`)* | No | Approval flag |
| `is_active` | `boolean` | Always | No | Soft-deactivation flag |
| `created_at` | `string` (ISO-8601 UTC) | **Always** | **No** | Server timestamp |
| `updated_at` | `string` (ISO-8601 UTC) | **Always** | **No** | Server timestamp |

**`CreateResourcePayload` / `UpdateResourcePayload`** (`workflows.py:223-252`, both `extra="forbid"` — stock counters, `is_active`, and on PATCH `resource_type`/`usage_mode` are rejected `422`):

| Payload | Field | JSON Type | Required | Nullable | Default | Omitted PATCH | Explicit `null` |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Create | `category_id` | `string` (UUID) | Yes | No | — | — | `422 VALIDATION_ERROR` |
| Create | `sku` | `string` (1–64) | Yes | No | — | — | `422 VALIDATION_ERROR` |
| Create | `name` | `string` (1–150) | Yes | No | — | — | `422 VALIDATION_ERROR` |
| Create | `resource_type` | enum | Yes | No | — | — | `422 VALIDATION_ERROR` |
| Create | `usage_mode` | enum | No | No | `"take_away"` | — | `422 VALIDATION_ERROR` |
| Create | `unit_of_measure` | `string` (1–30) | No | No | `"unit"` | — | `422 VALIDATION_ERROR` |
| Create | `description` | `string \| null` (<=2000) | No | Yes | `null` | — | Stored as `null` |
| Create | `location` | `string \| null` (<=150) | No | Yes | `null` | — | Stored as `null` |
| Create | `low_stock_threshold` | `string \| number` (`>=0`) | No | **No** | `"0"` | — | **`422 VALIDATION_ERROR`** |
| Create | `requires_approval` | `boolean` | No | No | `true` | — | `422 VALIDATION_ERROR` |
| Update | `category_id` | `string` (UUID) | No | Yes in schema | `null` | Preserved | Ignored (preserved) |
| Update | `sku` | `string` (1–64) | No | Yes in schema | `null` | Preserved | Ignored (preserved) |
| Update | `name` | `string` (1–150) | No | Yes in schema | `null` | Preserved | Ignored (preserved) |
| Update | `description` | `string \| null` (<=2000) | No | Yes | `null` | Preserved | **Clears to `null`** |
| Update | `unit_of_measure` | `string` (1–30) | No | Yes in schema | `null` | Preserved | Ignored (preserved) |
| Update | `location` | `string \| null` (<=150) | No | Yes | `null` | Preserved | **Clears to `null`** |
| Update | `low_stock_threshold` | `string \| number` (`>=0`) | No | **No** | Python `None` on omission (schema hook removes the displayed default) | **Preserved** | **`422 VALIDATION_ERROR`** |
| Update | `requires_approval` | `boolean` | No | Yes in schema | `null` | Preserved | Ignored (preserved) |

**Resource lifecycle rules (`backend/app/services/resources.py:273-597`):**
- Create always initializes all stock counters to `0.000` and `inventory_revision` to `"0"`. Category and all ancestors must be active (`409 LIFECYCLE_CONFLICT` if inactive).
- Moving `category_id` on PATCH checks active category and full ancestor chain (`409 LIFECYCLE_CONFLICT`).
- Changing `unit_of_measure` after **any** `inventory_movements` row exists for the resource fails with `409 UNIT_IMMUTABLE` (checked under the `Resource` row lock).
- Non-consumable `low_stock_threshold` must be an integer (`422 VALIDATION_ERROR`). Zero (`"0"` / `"0.000"`) is valid for all resource types.
- `POST /resources/{id}/deactivate`: No request body. Idempotent if already inactive. Allows deactivation with positive stock; **never** disposes of stock, cancels commitments, or cascades to assets/movements.
- `POST /resources/{id}/reactivate`: Requires `ReactivatePayload { reason }`. Idempotent if already active. Requires active category + all active ancestors (`409 LIFECYCLE_CONFLICT`). Emits `resource.reactivated` with top-level **`AuditLog.reason = clean_reason`** and **`after_data = {"is_active": true}`** (reason is **not** duplicated in `after_data`; `resources.py:587-596`; no cascade).

**Illustrative `POST /api/v1/inventory/resources` request & `201` response:**
Request

```json
{
  "category_id": "22222222-2222-4222-8222-222222222222",
  "sku": "PLA-BLK-175",
  "name": "PLA Filament Black 1.75mm",
  "resource_type": "consumable",
  "usage_mode": "take_away",
  "unit_of_measure": "kg",
  "description": "Standard 1 kg spool",
  "location": "Cabinet A-2",
  "low_stock_threshold": "5.000",
  "requires_approval": true
}
```

Response (201)

```json
{
  "id": "33333333-3333-4333-8333-333333333333",
  "category_id": "22222222-2222-4222-8222-222222222222",
  "name": "PLA Filament Black 1.75mm",
  "sku": "PLA-BLK-175",
  "description": "Standard 1 kg spool",
  "resource_type": "consumable",
  "usage_mode": "take_away",
  "unit_of_measure": "kg",
  "location": "Cabinet A-2",
  "on_hand_qty": "0.000",
  "reserved_qty": "0.000",
  "allocated_qty": "0.000",
  "unavailable_qty": "0.000",
  "available_qty": "0.000",
  "low_stock_threshold": "5.000",
  "inventory_revision": "0",
  "requires_approval": true,
  "is_active": true,
  "created_at": "2026-12-28T07:00:00Z",
  "updated_at": "2026-12-28T07:00:00Z"
}
```

**Illustrative `PATCH /api/v1/inventory/resources/{resource_id}` (clear `location`, update threshold, omit `description` to preserve):**
```json
{
  "location": null,
  "low_stock_threshold": "3.500"
}
```

**Admin resource filters, sorting & pagination (`GET /api/v1/inventory/resources`):**
- Filters (combined with SQL `AND`): `resource_type`, `usage_mode`, `requires_approval`, `is_active`, `category_id`, `low_stock_only` (exclusive: `avail > 0 AND avail <= threshold`), `out_of_stock_only` (`avail == 0`), `stock_status` (`in_stock` | `low_stock` | `out_of_stock`), `location` (escaped `ILIKE`), `min_available_qty`, `max_available_qty` (inclusive decimal bounds; `min > max` → `422`), `q` (escaped `ILIKE` on **`name`, `sku`, `location`**).
- Note: Conflicting filter combinations (e.g. `low_stock_only=true&out_of_stock_only=true`) combine via SQL `AND` and legitimately return `items: []`, `total: 0`.
- Sorting: `sort_by` ∈ `{ "name", "sku", "created_at", "updated_at", "available_qty", "on_hand_qty" }` (default `"name"`); `sort_order` ∈ `{ "asc", "desc" }` (default `"asc"`). Stable tie-breaker: `id ASC`. Unsupported `sort_by`/`sort_order` → `422 VALIDATION_ERROR`.
- Pagination: `limit` (`1–100`, default `20`), `offset` (`>= 0`, default `0`). `total` is the exact filtered count independent of `limit`/`offset`.

### 3.4 Student Catalog Projection (W05 — `inventory.browse`)

**Routes:**
- `GET /api/v1/inventory/catalog/resources` — active resources only; `limit` (1–100, def 20), `offset` (>=0), `resource_type?`, `category_id?`, `in_stock_only` (def `false`, `available_qty > 0`), `q?` (<=150, escaped `ILIKE` on **`name` only** — does not match `sku` or `location`). Sort fixed `name ASC, id ASC`.
- `GET /api/v1/inventory/catalog/resources/{resource_id}` — returns `404` if missing **or inactive**.
- `GET /api/v1/inventory/catalog/categories` — active categories only; `limit` (1–100, def 20), `offset` (>=0), `parent_id?`, `root_only` (def `false`), `q?` (<=100, escaped `ILIKE` on `name`/`slug`). Sort fixed `name ASC, id ASC`.

**Exact 10-field `CatalogResourceResponse` (`workflows.py:498-514`):**
`id`, `category_id`, `name`, `description`, `resource_type`, `usage_mode`, `unit_of_measure`, `requires_approval`, `in_stock`, `available_qty`.

**Explicitly excluded from student projection:** `sku`, `location` (**explicitly excluded** pending disclosure policy), `on_hand_qty`, `reserved_qty`, `allocated_qty`, `unavailable_qty`, `low_stock_threshold`, `is_active`, `inventory_revision`, `created_at`, `updated_at`, asset `notes`, individual asset identities (`asset_tag`, `serial_number`, asset UUIDs). Access requires the separate explicit **`inventory.browse`** grant (never added to student roles by `sync_permissions.py`).

**Exact 5-field `CatalogCategoryResponse` (`workflows.py:479-488`):**
`id`, `name`, `slug`, `description`, `parent_id` (excludes `is_active`, `created_at`, `updated_at`).

**Illustrative student JSON examples (no admin fields):**
GET /api/v1/inventory/catalog/categories item

```json
{
  "id": "22222222-2222-4222-8222-222222222222",
  "name": "3D Printing",
  "slug": "3d-printing",
  "description": "FDM filaments and print supplies",
  "parent_id": null
}
```

GET /api/v1/inventory/catalog/resources/{resource_id}

```json
{
  "id": "33333333-3333-4333-8333-333333333333",
  "category_id": "22222222-2222-4222-8222-222222222222",
  "name": "PLA Filament Black 1.75mm",
  "description": "Standard 1 kg spool",
  "resource_type": "consumable",
  "usage_mode": "take_away",
  "unit_of_measure": "kg",
  "requires_approval": true,
  "in_stock": true,
  "available_qty": "12.500"
}
```

> **Availability vs. eligibility caveat:** Current `in_stock` / `available_qty` reflects **point-in-time pool stock only**. It does **not** guarantee future onsite booking slot availability or request approval. Request creation (`POST /api/v1/requests`) and booking creation (`POST /api/v1/bookings` / `GET /api/v1/bookings/bookable-assets`) independently verify eligibility, active status, bookability, and time-window conflicts. Note also that `GET /api/v1/bookings/bookable-assets` (`bookings.create`) is separate and returns `location` for bookable onsite assets.

---

## 4. Asset Management

Source files: `backend/app/api/inventory.py:1101-1464`, `backend/app/schemas/workflows.py:344-427`, `backend/app/services/assets.py`, `backend/app/models/catalog.py:30-40, 260-368`.

### 4.1 Routes & Visibility

- **Directory:** `GET /api/v1/inventory/assets` (`R`) — includes **all statuses including `retired` and `lost`** unless filtered via `status`. Omits internal `notes`. Includes `resource_name` and `resource_sku`.
- **Resource-scoped list:** `GET /api/v1/inventory/resources/{resource_id}/assets` (`R`) — `404` if parent resource missing. Supports `limit`, `offset`, `status`, `is_bookable` only. Fixed sort `asset_tag ASC, id ASC`.
- **Non-admin detail:** `GET /api/v1/inventory/assets/{asset_id}` (`R`) — includes retired/lost units; **never** returns `notes`.
- **Admin detail:** `GET /api/v1/inventory/assets/{asset_id}/admin` (`R+M`) — returns `InventoryAssetAdminDetailResponse` including internal `notes`.
- **Register:** `POST /api/v1/inventory/resources/{resource_id}/assets` (`R+M`, `CSRF`, `K`) — registers **one** serialized asset (`qty = 1`) with `stock_receipt` movement. Parent resource must be active (`409 INACTIVE_RESOURCE`) and `resource_type` must be `"asset"` or `"reusable_tool"` (`422` for `"consumable"`).
- **Update metadata:** `PATCH /api/v1/inventory/assets/{asset_id}` (`R+M`, `CSRF`) — metadata only; `status`, `resource_id`, `resource_type`, `usage_mode`, and stock counters are rejected (`422`, `extra="forbid"`). Returns `InventoryAssetResponse` (**no `notes`**).
- **Retire:** `POST /api/v1/inventory/assets/{asset_id}/retire` (`R+M`, `CSRF`, `K`) — soft-retires an `available` unit (`status = "retired"`, `is_bookable = false`, `max_booking_duration_minutes = null`) with `retirement_disposal` movement (`qty = 1`). Does **not** require `resource.is_active` (permits reconciling/retiring an available asset under an inactive resource).

> **UUID distinction:** A `resource_id` identifies the catalog group/pool (and holds aggregate counters and `inventory_revision`). An `asset_id` identifies one physical serialized unit (`qty = 1` always). Aggregate resource quantities **do not** identify which specific `asset_id` units are reserved or available. Use `resource_id` as `target_id` for `asset_register`, and **`asset_id`** as `target_id` for `asset_retire` (see Section 9).

### 4.2 Statuses, Conditions & Metadata Rules

- **All 7 `AssetStatus` values** (`catalog.py:30-38`, serialized as plain `string`): `"available"` *(default on registration)*, `"reserved"`, `"allocated"`, `"maintenance"`, `"damaged"`, `"lost"`, `"retired"`.
- **All 5 `condition` values** (`catalog.py:39`): `"new"`, `"good"` *(default)*, `"fair"`, `"damaged"`, `"unusable"`.
  - Registration accepts only `"new"`, `"good"`, `"fair"`.
  - Metadata `PATCH` schema accepts all 5, but service guards reject setting `"damaged"` or `"unusable"` on an `"available"` asset (`409 LIFECYCLE_CONFLICT` — use damage/maintenance workflows) and reject marking a `"damaged"`/`"unusable"` asset `is_bookable = true` (`409 LIFECYCLE_CONFLICT`).
  - Terminal statuses (`"retired"`, `"lost"`) reject **all** metadata `PATCH` updates (`409 LIFECYCLE_CONFLICT`).
- **Tag & serial uniqueness:** `asset_tag` (1–64 chars, required, unique); `serial_number` (<=100 chars, optional/nullable, unique when non-null). Collisions (including concurrent races) return `409 DUPLICATE_IDENTIFIER` (without field metadata — see Section 7).
- **Bookability constraints (`assets.py:72-89`, DB CHECK constraints):**
  - `is_bookable = true` requires `usage_mode IN ("onsite_only", "both")` (`422` for `"take_away"`).
  - `is_bookable = false` requires `max_booking_duration_minutes = null` (`422` otherwise).
  - `max_booking_duration_minutes`, when set, must be an integer **`1` through `2147483647` inclusive** (`MAX_BOOKING_DURATION_MINUTES = 2**31 - 1`, `backend/app/models/catalog.py:30`, `assets.py:86-92`). Values `2147483648`, `0`, and negative integers are rejected with `422 VALIDATION_ERROR` (preserving existing validation detail shape). No migration or DB column type change was required; historical valid registration replays remain supported.
- **PATCH omission vs. explicit `null` (`UpdateAssetPayload`):**
  - `asset_tag`, `condition`, `is_bookable`: omitted = preserved; explicit `null` = ignored (preserved).
  - `serial_number`, `max_booking_duration_minutes`, `location`, `purchased_at`, `notes`: omitted = preserved; explicit `null` = **clears to `null`**.
- **Retirement blockers (`assets.py:400-463`, all `409 LIFECYCLE_CONFLICT`):**
  - Already `retired`, or status != `"available"`.
  - Any allocation in `("active", "partially_returned")`.
  - Any booking in `("pending", "approved", "checked_in")`.
  - Any maintenance record in `("planned", "in_progress")`.
  - Any damage report in `("open", "investigating", "repairing")`.
- **Lifecycle & restoration integrity (Phase 4.8.3K-A / K-B / L-B.1b / L-B.2b):**
  - **No metadata restoration bypass:** `PATCH /api/v1/inventory/assets/{asset_id}` blocks restoring `damaged`/`unusable` back to operational conditions (`new`/`good`/`fair`) with `409 LIFECYCLE_CONFLICT`; restoration must go through authorized damage resolution or maintenance completion.
  - **Operational allocation guard:** Shared serialized allocation claiming (`_lock_and_claim_asset`, `backend/app/services/allocations.py:84-87`) rejects assets in `NON_OPERATIONAL_CONDITIONS` (`damaged`, `unusable`) with `409 Conflict`.
  - **Authorized restoration eligibility (`restore_asset_if_eligible`, `backend/app/services/damage.py:39-135`):**
    - Restores **only** from `status IN ("damaged", "maintenance")` to a restorable condition (`new`, `good`, `fair`). **`lost` and `retired` assets cannot be restored** through these workflows.
    - Blocked (returns `false`, no restoration) when **any** active or `partially_returned` allocation exists, or when sibling unresolved damage reports (`open`, `investigating`, `repairing`) or active maintenance records (`planned`, `in_progress`) remain open.
    - Releases **only** an exact attributed hold (`held == 1`, grouped per `asset_id` with `HAVING sum > 0` so pooled `NULL` buckets cannot offset or trigger duplicate `unavailable_qty` release).
  - **Frontend refresh rule:** A `200` response from damage resolution or maintenance completion does **not** guarantee asset availability was restored (and HTTP closure responses do **not** expose `asset_restored`). Always refresh authoritative asset and resource state separately.
  - **Preserved workflow limitation:** Maintenance scheduling may accept a `retired` asset without restoring its status or stock; deferred for future joint workflow review (Phase 5 endpoint contracts are not expanded here).
- **Audit note:** `asset.registered` and `asset.retired` record `reason` in `movement.reason` (and `after_data["reason"]` for `asset.retired`), while top-level `AuditLog.reason` is `null` for those two actions. Updating `notes` audits `"notes_updated": true` without writing raw note text into `audit_logs`.

### 4.3 Asset Filters, Search, Sorting, Totals, Cached Lookups & Unsupported Filters

**Supported filters on `GET /api/v1/inventory/assets` (combined with SQL `AND`):**
- `resource_id`, `status` *(single value only)*, `condition`, `category_id`, `is_bookable`, `usage_mode`, `q` (escaped `ILIKE` on **`asset_tag`, `serial_number`, `location`, `Resource.name`, `Resource.sku`**).
- Sort: `sort_by` ∈ `{ "asset_tag", "created_at", "updated_at", "status", "condition" }` (default `"asset_tag"`); `sort_order` ∈ `{ "asc", "desc" }` (default `"asc"`). Tie-breaker: `id ASC`.
- Pagination: `limit` (`1–100`, default `20`), `offset` (`>= 0`, default `0`).

**Supported filters on `GET /api/v1/inventory/resources/{resource_id}/assets`:**
- **Only** `limit`, `offset`, `status`, `is_bookable` (fixed sort `asset_tag ASC, id ASC`). `condition`, `usage_mode`, `category_id`, `q`, `sort_by`, and `sort_order` are **not** supported on this route.

**Explicitly unsupported filters on `GET /api/v1/inventory/assets`:**
- Multi-value / comma-separated `status` (e.g., `status=maintenance,damaged` does not match rows)
- `needs_attention` or `exclude_retired` shortcut parameters
- Standalone exact-match `asset_tag`, `serial_number`, or `location` query parameters (use `q` substring search instead)
- Parent `is_active` filter (assets under inactive parent resources are still returned)
- `purchased_at`, `created_at`, or `updated_at` date-range filters
- `max_booking_duration_minutes` filter or `notes` text search

**Exact server-side asset totals (never filter just the loaded page):**
Read `.total` from `limit=1` queries while keeping the **exact same non-status filters** (`resource_id`, `condition`, `category_id`, `is_bookable`, `usage_mode`, `q`) across every query:

```http
# Registered (all statuses, INCLUDING retired and lost)
GET /api/v1/inventory/assets?limit=1

# Available
GET /api/v1/inventory/assets?status=available&limit=1

# Allocated
GET /api/v1/inventory/assets?status=allocated&limit=1

# Needs Attention = maintenance + damaged (EXCLUDING lost; two calls because multi-status is unsupported)
GET /api/v1/inventory/assets?status=maintenance&limit=1
GET /api/v1/inventory/assets?status=damaged&limit=1
```

**Cached authorized parent resource & category lookups:**
- `InventoryAssetResponse` includes `resource_name` and `resource_sku` on list/detail `GET` routes, but omits `category_id`, `category_name`, and `unit_of_measure` (and mutation responses set `resource_name`/`resource_sku` to `null`).
- For callers holding `inventory.read`, cache authorized `GET /api/v1/inventory/resources` and `GET /api/v1/inventory/categories` lookups (e.g., keyed by ID in query cache/memory) instead of issuing N+1 per-row requests. Never substitute admin lookups for student `inventory.browse` screens.

### 4.4 Complete Asset Request & Response Field Tables (`backend/app/schemas/workflows.py:344-427`)

*(See §3.2 for distinction between request requiredness, model defaults, nullability, pending OpenAPI snapshot verification, and successful response key presence.)*

**`CreateAssetPayload` (`extra="forbid"`):**

| Field | JSON Type | Required | Nullable | Default | Limits / Rules |
| --- | --- | --- | --- | --- | --- |
| `asset_tag` | `string` | Yes | No | — | 1–64 chars (trimmed), unique |
| `serial_number` | `string \| null` | No | Yes | `null` | <=100 chars (trimmed; blank → `null`), unique when non-null |
| `condition` | enum | No | No | `"good"` | `"new" \| "good" \| "fair"` only on registration |
| `is_bookable` | `boolean` | No | No | `false` | `true` requires `usage_mode IN ("onsite_only", "both")` |
| `max_booking_duration_minutes` | `integer \| null` | No | Yes | `null` | `1..2147483647` inclusive (`MAX_BOOKING_DURATION_MINUTES`); must be `null` when `is_bookable` is `false`; `422 VALIDATION_ERROR` otherwise |
| `location` | `string \| null` | No | Yes | `null` | <=150 chars (trimmed; blank → `null`) |
| `purchased_at` | `string \| null` (`YYYY-MM-DD`) | No | Yes | `null` | ISO date |
| `notes` | `string \| null` | No | Yes | `null` | <=2000 chars (trimmed; blank → `null`; never returned on non-admin routes) |
| `reason` | `string` | No | No | `"Initial serialized asset registration"` | 1–2000 chars (trimmed, nonblank) |
| `idempotency_key` | `string \| null` | No | Yes | `null` | Legacy body compat, <=128 chars; prefer single `Idempotency-Key` header |

**`UpdateAssetPayload` (`extra="forbid"` — `status`, `resource_id`, `resource_type`, `usage_mode` forbidden):**

| Field | JSON Type | Required | Nullable | Default | Limits / Rules | Omitted PATCH | Explicit `null` |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `asset_tag` | `string` | No | Yes in schema | `null` | 1–64 chars (trimmed), unique | Preserved | Ignored (preserved) |
| `serial_number` | `string \| null` | No | Yes | `null` | <=100 chars (trimmed; blank → `null`), unique when non-null | Preserved | **Clears to `null`** |
| `condition` | enum | No | Yes in schema | `null` | `"new" \| "good" \| "fair" \| "damaged" \| "unusable"`; blocked on `available` or `is_bookable=true` if `damaged`/`unusable` (`409 LIFECYCLE_CONFLICT`) | Preserved | Ignored (preserved) |
| `is_bookable` | `boolean` | No | Yes in schema | `null` | Must match `usage_mode` and operational `condition` | Preserved | Ignored (preserved) |
| `max_booking_duration_minutes` | `integer \| null` | No | Yes | `null` | `1..2147483647` inclusive (`MAX_BOOKING_DURATION_MINUTES`); must be `null` when `is_bookable=false`; `422 VALIDATION_ERROR` otherwise | Preserved | **Clears to `null`** |
| `location` | `string \| null` | No | Yes | `null` | <=150 chars (trimmed; blank → `null`) | Preserved | **Clears to `null`** |
| `purchased_at` | `string \| null` (`YYYY-MM-DD`) | No | Yes | `null` | ISO date | Preserved | **Clears to `null`** |
| `notes` | `string \| null` | No | Yes | `null` | <=2000 chars (trimmed; blank → `null`) | Preserved | **Clears to `null`** |

**`RetireAssetPayload` (`extra="forbid"`):**

| Field | JSON Type | Required | Nullable | Default | Limits / Rules |
| --- | --- | --- | --- | --- | --- |
| `reason` | `string` | Yes | No | — | 1–2000 chars (trimmed, nonblank) |
| `idempotency_key` | `string \| null` | No | Yes | `null` | Legacy body compat, <=128 chars; prefer single `Idempotency-Key` header |

**`InventoryAssetResponse` & `InventoryAssetAdminDetailResponse`:**

| Field | JSON Type | Key Present | Nullable | Notes |
| --- | --- | --- | --- | --- |
| `id` | `string` (UUID) | Yes | No | Serialized asset UUID (distinct from `resource_id`) |
| `resource_id` | `string` (UUID) | Yes | No | Parent resource UUID |
| `resource_type` | `string` | Yes | No | `"asset" \| "reusable_tool"` |
| `usage_mode` | `string` | Yes | No | `"take_away" \| "onsite_only" \| "both"` |
| `asset_tag` | `string` | Yes | No | Unique tag |
| `serial_number` | `string \| null` | Yes | Yes | Unique when non-null |
| `status` | `string` | Yes | No | One of 7 statuses; default `"available"` |
| `condition` | `string` | Yes | No | One of 5 conditions |
| `is_bookable` | `boolean` | Yes | No | Bookability flag |
| `max_booking_duration_minutes` | `integer \| null` | Yes | Yes | Integer `1..2147483647` when set |
| `location` | `string \| null` | Yes | Yes | Physical asset location |
| `purchased_at` | `string \| null` (`YYYY-MM-DD`) | Yes | Yes | Purchase date |
| `resource_name` | `string \| null` | Yes | Yes | Populated on list/detail `GET`; **`null` on mutation responses** |
| `resource_sku` | `string \| null` | Yes | Yes | Populated on list/detail `GET`; **`null` on mutation responses** |
| `created_at` | `string` (ISO-8601 UTC) | Yes | No | Server timestamp (microsecond `TIMESTAMPTZ`) |
| `updated_at` | `string` (ISO-8601 UTC) | Yes | No | Server timestamp (microsecond `TIMESTAMPTZ`) |
| `notes` *(AdminDetail only)* | `string \| null` | Yes *(only on `GET /assets/{id}/admin`)* | Yes | **Omitted** from `InventoryAssetResponse` and `AssetOperationResponse` |

**`AssetOperationResponse` (returned by `POST /resources/{id}/assets` and `POST /assets/{id}/retire`):**
- Always emitted: non-null `asset`, `resource`, `movement` and `replayed`.
- The `asset` uses `InventoryAssetResponse` and excludes `notes`. The `movement` uses `InventoryMovementResponse` and emits `null` for `resource_name`, `resource_sku`, `asset_tag` and `actor_name`.
- `replayed` has model default `false` and is `true` on exact replay.

### 4.5 Illustrative Asset JSON Examples

POST /api/v1/inventory/resources/{resource_id}/assets (header: Idempotency-Key: asset-reg-001)

```json
{
  "asset_tag": "PRUSA-MK4-001",
  "serial_number": "SN-MK4-2026-0001",
  "condition": "new",
  "is_bookable": true,
  "max_booking_duration_minutes": 180,
  "location": "Bench 4",
  "purchased_at": "2026-11-15",
  "notes": "Calibrated on arrival",
  "reason": "Initial serialized asset registration"
}
```

Response (201 new; 200 with replayed=true on exact replay) — note: NO notes field

```json
{
  "asset": {
    "id": "44444444-4444-4444-8444-444444444444",
    "resource_id": "55555555-5555-4555-8555-555555555555",
    "resource_type": "asset",
    "usage_mode": "both",
    "asset_tag": "PRUSA-MK4-001",
    "serial_number": "SN-MK4-2026-0001",
    "status": "available",
    "condition": "new",
    "is_bookable": true,
    "max_booking_duration_minutes": 180,
    "location": "Bench 4",
    "purchased_at": "2026-11-15",
    "resource_name": null,
    "resource_sku": null,
    "created_at": "2026-12-28T07:05:00Z",
    "updated_at": "2026-12-28T07:05:00Z"
  },
  "resource": {
    "id": "55555555-5555-4555-8555-555555555555",
    "category_id": "22222222-2222-4222-8222-222222222222",
    "name": "Prusa MK4 3D Printer",
    "sku": "PRN-MK4",
    "description": null,
    "resource_type": "asset",
    "usage_mode": "both",
    "unit_of_measure": "unit",
    "location": "Fabrication Bay",
    "on_hand_qty": "1.000",
    "reserved_qty": "0.000",
    "allocated_qty": "0.000",
    "unavailable_qty": "0.000",
    "available_qty": "1.000",
    "low_stock_threshold": "0.000",
    "inventory_revision": "1",
    "requires_approval": true,
    "is_active": true,
    "created_at": "2026-12-28T07:00:00Z",
    "updated_at": "2026-12-28T07:05:00Z"
  },
  "movement": {
    "id": "66666666-6666-4666-8666-666666666666",
    "resource_id": "55555555-5555-4555-8555-555555555555",
    "resource_type": "asset",
    "asset_id": "44444444-4444-4444-8444-444444444444",
    "movement_type": "stock_receipt",
    "quantity": "1.000",
    "on_hand_before": "0.000",
    "on_hand_after": "1.000",
    "reserved_before": "0.000",
    "reserved_after": "0.000",
    "allocated_before": "0.000",
    "allocated_after": "0.000",
    "unavailable_before": "0.000",
    "unavailable_after": "0.000",
    "actor_id": "77777777-7777-4777-8777-777777777777",
    "reason": "Initial serialized asset registration",
    "reference_type": null,
    "reference_id": null,
    "resource_name": null,
    "resource_sku": null,
    "asset_tag": null,
    "actor_name": null,
    "created_at": "2026-12-28T07:05:00Z"
  },
  "replayed": false
}
```
*(Notice: mutation responses populate `resource_name`/`resource_sku`/`asset_tag`/`actor_name` as `null` because they serialize the ORM row directly without the directory/ledger join. List and detail GETs populate `resource_name`/`resource_sku` on assets and all 4 labels on `/movements`.)*

GET /api/v1/inventory/assets/{asset_id}/admin (200 — requires inventory.read + inventory.manage)

```json
{
  "id": "44444444-4444-4444-8444-444444444444",
  "resource_id": "55555555-5555-4555-8555-555555555555",
  "resource_type": "asset",
  "usage_mode": "both",
  "asset_tag": "PRUSA-MK4-001",
  "serial_number": "SN-MK4-2026-0001",
  "status": "available",
  "condition": "new",
  "is_bookable": true,
  "max_booking_duration_minutes": 180,
  "location": "Bench 4",
  "purchased_at": "2026-11-15",
  "resource_name": "Prusa MK4 3D Printer",
  "resource_sku": "PRN-MK4",
  "created_at": "2026-12-28T07:05:00Z",
  "updated_at": "2026-12-28T07:05:00Z",
  "notes": "Calibrated on arrival"
}
```

POST /api/v1/inventory/assets/{asset_id}/retire (header: Idempotency-Key: asset-retire-001)

```json
{ "reason": "End-of-life chassis wear" }
```

Returns 200 AssetOperationResponse with movement.movement_type="retirement_disposal", asset.status="retired", asset.is_bookable=false, replayed=false

---

## 5. Stock Operations, Movement Ledger & Stock Classification

Source files: `backend/app/api/inventory.py:543-990`, `backend/app/services/resources.py:600-877`, `backend/app/services/inventory.py`, `backend/app/models/inventory.py`.

### 5.1 Operation Eligibility Matrix

All five mutation endpoints require `inventory.read` + `inventory.manage` + `CSRF` + single `Idempotency-Key` header (or legacy body `idempotency_key`).

| Operation & Exact Path | `resource_type` | Active Resource | Inactive Resource | Quantity Constraints | `reason` | `expected_revision` | Movement Type | Key Errors (`code`) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `POST /api/v1/inventory/resources/{id}/receipts` | **`consumable` only** *(new `asset`/`reusable_tool` → `422`)* | Allowed | **Blocked** (`409 INACTIVE_RESOURCE`) | `quantity > 0` (`<=3` dp) | Required nonblank (<=2000) | Optional | `stock_receipt` | `INACTIVE_RESOURCE`, `STALE_INVENTORY_REVISION`, `IDEMPOTENCY_KEY_REUSED`, `LEGACY_RECONCILIATION_REQUIRED`, `VALIDATION_ERROR` |
| `POST /api/v1/inventory/resources/{id}/adjustments` (`consumable_adjustment`) | **`consumable` only** *(new `asset`/`reusable_tool` → `422`)* | Allowed | **Blocked** (`409 INACTIVE_RESOURCE`) | Either sign, nonzero, exact decimal (`<=3` dp) | Required nonblank (<=2000) | Optional | `consumable_adjustment` | `INACTIVE_RESOURCE`, `INSUFFICIENT_STOCK`, `STALE_INVENTORY_REVISION`, `VALIDATION_ERROR` |
| `POST /api/v1/inventory/resources/{id}/adjustments` (`admin_correction`) | **`consumable` only** *(new `asset`/`reusable_tool` → `422`)* | Allowed | **Allowed** (controlled correction) | Either sign, nonzero, exact decimal (`<=3` dp) | Required nonblank (<=2000) | Optional | `admin_correction` | `INSUFFICIENT_STOCK`, `STALE_INVENTORY_REVISION`, `VALIDATION_ERROR` |
| `POST /api/v1/inventory/resources/{id}/adjustments` (`loss_write_off`) | **`consumable` only** *(new `asset`/`reusable_tool` → `422`)* | Allowed | **Allowed** (controlled write-off) | `quantity_delta < 0` **only** (`<=3` dp) | Required nonblank (<=2000) | Optional | `loss_write_off` | `INSUFFICIENT_STOCK`, `STALE_INVENTORY_REVISION`, `VALIDATION_ERROR` |
| `POST /api/v1/inventory/resources/{id}/physical-counts` *(plural!)* | **`consumable` only** *(new `asset`/`reusable_tool` → `422`)* | Allowed | **Allowed** (reconciliation) | `counted_quantity >= 0` (`<=3` dp) | Required nonblank (<=2000) | **Mandatory** | `consumable_adjustment`, or `null` if zero-diff | `STALE_INVENTORY_REVISION`, `INSUFFICIENT_STOCK`, `IDEMPOTENCY_KEY_REUSED`, `VALIDATION_ERROR` |
| `POST /api/v1/inventory/resources/{id}/assets` | `asset` or `reusable_tool` **only** | Allowed | **Blocked** (`409 INACTIVE_RESOURCE`) | Implicit `1` per serialized unit | Default `"Initial serialized asset registration"` (nonblank <=2000) | Not accepted | `stock_receipt` | `INACTIVE_RESOURCE`, `DUPLICATE_IDENTIFIER`, `IDEMPOTENCY_KEY_REUSED`, `VALIDATION_ERROR` |
| `POST /api/v1/inventory/assets/{asset_id}/retire` | `asset` or `reusable_tool` | Allowed | **Allowed** (if asset is `available` with no blockers) | Implicit `1` per serialized unit | Required nonblank (<=2000) | Not accepted | `retirement_disposal` | `LIFECYCLE_CONFLICT`, `INSUFFICIENT_STOCK`, `IDEMPOTENCY_KEY_REUSED`, `VALIDATION_ERROR` |

For a new adjustment, validate the sign alongside quantity precision and bounds, resource type and lifecycle eligibility, and the resulting stock balances. For example, the new on-hand balance must cover reserved plus unavailable stock. If a revision is supplied, a valid stale value fails with `409 STALE_INVENTORY_REVISION` after exact replay resolution (`backend/app/services/resources.py:619–650, 745–774`, `backend/app/services/inventory.py:143–177`).

**Jointly approved non-consumable aggregate stock policy (supersedes earlier unserialized acceptance prose):**
- **Active `consumable`:** Receipts, `consumable_adjustment`, `admin_correction`, `loss_write_off`, and physical counts are supported under normal guards.
- **Inactive `consumable`:** Routine `stock_receipt` and `consumable_adjustment` are blocked (`409 INACTIVE_RESOURCE`); only `admin_correction`, `loss_write_off`, and physical counts remain allowed under existing guards.
- **`asset` and `reusable_tool` (all new aggregate mutations prohibited):** `_require_aggregate_consumable()` (`backend/app/services/resources.py:143-147`) blocks **all new** aggregate receipts, adjustments (`consumable_adjustment`, `admin_correction`, `loss_write_off`), and physical counts with **`422 VALIDATION_ERROR`**, preserving established earlier precedence (input validation → inactive-resource routine check → non-consumable integer physical-count check → stale `expected_revision` `409` → aggregate-consumable `422`).
- **Historical durability preserved:** Pre-existing committed non-consumable durable records remain **valid** — exact W10 replay (`200`, `replayed: true`) and W11 outcome lookup continue to succeed ahead of inactive-resource and non-consumable guards (verified in Phase 4.8.3L-A).
- **Individual serialized units:** Add units via **`POST /api/v1/inventory/resources/{resource_id}/assets`** (active parent required) and retire via **`POST /api/v1/inventory/assets/{asset_id}/retire`** (inactive parent permitted when the asset is `available` with no active blockers). Positive-stock pooled (asset-less) `reusable_tool` provisioning is deferred to Phase 5 contract review.

### 5.1A Complete Stock & Movement Request/Response Field Tables (`backend/app/schemas/workflows.py:262-343`)

**`StockReceiptPayload` (`extra="forbid"`):**

| Field | JSON Type | Required | Nullable | Default | Limits / Rules |
| --- | --- | --- | --- | --- | --- |
| `quantity` | `string \| number` | Yes | No | — | `> 0`, finite, `NUMERIC(14,3)` exact (`<=3` dp; new mutations are `consumable` only) |
| `reason` | `string` | Yes | No | — | 1–2000 chars (trimmed, nonblank) |
| `expected_revision` | `integer \| string \| null` | No | Yes | `null` | Send an ASCII decimal string when supplying a revision. Omission and `null` skip the revision check. See §6 for schema coercion and parser rules. |
| `reference_type` | `string \| null` | No | Yes | `null` | <=50 chars; **paired with `reference_id`** |
| `reference_id` | `string \| null` (UUID) | No | Yes | `null` | **Paired with `reference_type`** |
| `idempotency_key` | `string \| null` | No | Yes | `null` | Legacy body compat, <=128 chars; prefer single `Idempotency-Key` header |

**`StockAdjustmentPayload` (`extra="forbid"`):**

| Field | JSON Type | Required | Nullable | Default | Limits / Rules |
| --- | --- | --- | --- | --- | --- |
| `movement_type` | enum | Yes | No | — | `"consumable_adjustment" \| "admin_correction" \| "loss_write_off"` |
| `quantity_delta` | `string \| number` | Yes | No | — | `loss_write_off` requires a negative delta. `consumable_adjustment` and `admin_correction` accept either sign for eligible active/inactive consumables. Zero is rejected. Use finite, exact `NUMERIC(14,3)` values (`<=3` dp). New non-consumable adjustments are prohibited (`422 VALIDATION_ERROR`). See §5.1. |
| `reason` | `string` | Yes | No | — | 1–2000 chars (trimmed, nonblank) |
| `expected_revision` | `integer \| string \| null` | No | Yes | `null` | Send an ASCII decimal string when supplying a revision. Omission and `null` skip the revision check. See §6 for schema coercion and parser rules. |
| `reference_type` | `string \| null` | No | Yes | `null` | <=50 chars; **paired with `reference_id`** |
| `reference_id` | `string \| null` (UUID) | No | Yes | `null` | **Paired with `reference_type`** |
| `idempotency_key` | `string \| null` | No | Yes | `null` | Legacy body compat, <=128 chars; prefer single `Idempotency-Key` header |

**`PhysicalCountPayload` (`extra="forbid"`):**

| Field | JSON Type | Required | Nullable | Default | Limits / Rules |
| --- | --- | --- | --- | --- | --- |
| `counted_quantity` | `string \| number` | Yes | No | — | `>= 0`, finite, `NUMERIC(14,3)` exact (`<=3` dp); normalize `-0` to `"0"`. New non-consumable physical counts are prohibited (`422 VALIDATION_ERROR`; fractional check precedes it). |
| `expected_revision` | `integer \| string` | **Yes** | **No** | — | Send a non-null ASCII decimal string. See §6 for schema coercion and parser rules. |
| `reason` | `string` | Yes | No | — | 1–2000 chars (trimmed, nonblank) |
| `idempotency_key` | `string \| null` | No | Yes | `null` | Legacy body compat, <=128 chars; prefer single `Idempotency-Key` header |

**`StockOperationResponse`:** Every success emits non-null `resource` (`InventoryResourceResponse`), `movement` (`InventoryMovementResponse`) and `replayed` (`boolean`, model default `false`).

**`PhysicalCountResponse`:** Every success emits non-null `resource` plus `movement` (`InventoryMovementResponse` or `null`, model default `None`), `no_change` and `replayed` (non-null booleans, both default `false`). A zero-difference count has `movement: null` and `no_change: true`.

**`InventoryMovementResponse` (returned inside operation responses & `GET /movements`):**

| Field | JSON Type | Key Present | Nullable | Notes |
| --- | --- | --- | --- | --- |
| `id` | `string` (UUID) | Yes | No | Ledger row UUID |
| `resource_id` | `string` (UUID) | Yes | No | Parent resource UUID (no `unit_of_measure` on this schema) |
| `resource_type` | `string` | Yes | No | `"asset" \| "reusable_tool" \| "consumable"` |
| `asset_id` | `string \| null` (UUID) | Yes | Yes | `null` for pool/consumable/unserialized movements |
| `movement_type` | `string` | Yes | No | One of 13 canonical movement types |
| `quantity` | `string` (decimal) | Yes | No | Positive `NUMERIC(14,3)` magnitude |
| `on_hand_before` / `on_hand_after` | `string` (decimal) | Yes | No | Exact snapshots before/after |
| `reserved_before` / `reserved_after` | `string` (decimal) | Yes | No | Exact snapshots before/after |
| `allocated_before` / `allocated_after` | `string` (decimal) | Yes | No | Exact snapshots before/after |
| `unavailable_before` / `unavailable_after` | `string` (decimal) | Yes | No | Exact snapshots before/after |
| `actor_id` | `string` (UUID) | Yes | No | Acting user UUID |
| `reason` | `string` | Yes | No | Nonblank text |
| `reference_type` | `string \| null` | Yes | Yes | Paired with `reference_id` |
| `reference_id` | `string \| null` (UUID) | Yes | Yes | Paired with `reference_type` |
| `resource_name` | `string \| null` | Yes | Yes | **Current joined label** on `GET /movements` (`null` on mutation responses) |
| `resource_sku` | `string \| null` | Yes | Yes | **Current joined label** on `GET /movements` (`null` on mutation responses) |
| `asset_tag` | `string \| null` | Yes | Yes | **Current joined label** on `GET /movements` (`null` on mutation responses) |
| `actor_name` | `string \| null` | Yes | Yes | **Current joined label** on `GET /movements` (`null` on mutation responses) |
| `created_at` | `string` (ISO-8601 UTC) | Yes | No | PostgreSQL `TIMESTAMPTZ` (microsecond precision) |

**Audit reason alignment (W13):**
- **`resource.reactivated`** (`resources.py:587-596`): stores the trimmed reason in top-level **`AuditLog.reason`** only; **`after_data`** contains `{"is_active": true}` (**not** duplicated).
- **`inventory.stock_receipt_recorded`**, **`inventory.stock_adjusted`**, **`inventory.physical_count_verified`**, and **`inventory.physical_count_adjusted`** (`resources.py:699-701, 830-832, 872-874`): write the trimmed reason to **both** top-level `AuditLog.reason` and `after_data["reason"]`.
- Optional `reference_type` / `reference_id` on receipts and adjustments must be **both set or both omitted** (`422 VALIDATION_ERROR`).

### 5.2 Zero-Difference Physical Count Behavior

When `counted_quantity == resource.on_hand_qty` (under valid mandatory `expected_revision`):
- HTTP status: **`200`** (not `201`).
- Response: `no_change: true`, `movement: null`, `replayed: false`, `resource.inventory_revision` **unchanged**.
- Database side effects: records `audit_logs` row with `action = "inventory.physical_count_verified"`, `reason = clean_reason`, `after_data.no_change = true`. Inserts **no** `inventory_movements` row. **Stores** the durable `idempotency_records` row (`response_status = 200`).
- Exact replay with the same key: returns `200`, `no_change: true`, `movement: null`, `replayed: true`, and emits **no new audit log**.

**Illustrative stock & physical-count JSON examples:**
POST /api/v1/inventory/resources/{resource_id}/receipts (header: Idempotency-Key: rcpt-2026-001)

```json
{
  "quantity": "10.500",
  "reason": "PO-4821 delivery",
  "expected_revision": "0",
  "reference_type": null,
  "reference_id": null
}
```

POST /api/v1/inventory/resources/{resource_id}/adjustments (header: Idempotency-Key: adj-2026-001)

```json
{
  "movement_type": "loss_write_off",
  "quantity_delta": "-1.250",
  "reason": "Damaged spool discarded after inspection"
}
```

POST /api/v1/inventory/resources/{resource_id}/adjustments (header: Idempotency-Key: adj-2026-002). A downward admin correction also uses a negative delta.

```json
{
  "movement_type": "admin_correction",
  "quantity_delta": "-0.500",
  "reason": "Correct an overstated stock entry"
}
```

POST /api/v1/inventory/resources/{resource_id}/physical-counts (header: Idempotency-Key: pc-2026-001)

```json
{
  "counted_quantity": "9.250",
  "expected_revision": "2",
  "reason": "Monthly cycle count"
}
```

Response (200 — zero-difference count; movement is null, revision unchanged)

```json
{
  "resource": {
    "id": "33333333-3333-4333-8333-333333333333",
    "category_id": "22222222-2222-4222-8222-222222222222",
    "name": "PLA Filament Black 1.75mm",
    "sku": "PLA-BLK-175",
    "description": "Standard 1 kg spool",
    "resource_type": "consumable",
    "usage_mode": "take_away",
    "unit_of_measure": "kg",
    "location": "Cabinet A-2",
    "on_hand_qty": "9.250",
    "reserved_qty": "0.000",
    "allocated_qty": "0.000",
    "unavailable_qty": "0.000",
    "available_qty": "9.250",
    "low_stock_threshold": "5.000",
    "inventory_revision": "2",
    "requires_approval": true,
    "is_active": true,
    "created_at": "2026-12-28T07:00:00Z",
    "updated_at": "2026-12-28T07:10:00Z"
  },
  "movement": null,
  "no_change": true,
  "replayed": false
}
```
*(When `counted_quantity != on_hand_qty`, status is `201`, `no_change: false`, `movement` is the populated `InventoryMovementResponse`, and `resource.inventory_revision` increments by `1`.)*

### 5.3 Movement Ledger (`GET /api/v1/inventory/movements` — Read-Only)

- **All 13 canonical `movement_type` values** (`backend/app/models/inventory.py:24-38`):
  `stock_receipt`, `pool_reservation`, `reservation_release`, `checkout_allocation`, `physical_return`, `consumable_issue`, `consumable_adjustment`, `damage_mark_unavailable`, `maintenance_start`, `maintenance_complete`, `loss_write_off`, `retirement_disposal`, `admin_correction`.
- **8 balance snapshots on every row** (all exact `NUMERIC(14,3)` decimal strings):
  `on_hand_before`, `on_hand_after`, `reserved_before`, `reserved_after`, `allocated_before`, `allocated_after`, `unavailable_before`, `unavailable_after`.
- **Filters (`AND`):** `resource_id`, `asset_id`, `movement_type` (validated against the 13 values → `422`), `actor_id`, `from_time` (tz-aware, **inclusive `>=`**), `to_time` (tz-aware, **inclusive `<=`**; `from_time > to_time` → `422`), `reference_type` + `reference_id` (must be **both provided or both omitted** → `422`), `q` (escaped `ILIKE` on **`Resource.name`, `Resource.sku`, `ResourceAsset.asset_tag`, `InventoryMovement.reason`**).
- **Timestamp precision & encoding:** Naive timestamps (without `Z` or `±HH:MM`) return `422 VALIDATION_ERROR`. PostgreSQL `TIMESTAMPTZ` stores **microsecond** precision (serialized ISO-8601); preserve full precision when filtering exact inclusive boundaries. Always encode query params with `URLSearchParams` so `+00:00` is percent-encoded.
- **Current labels & unit lookup:** `resource_name`, `resource_sku`, `asset_tag`, and `actor_name` are **current joined labels**, not historical snapshots at movement time. `unit_of_measure` is **not** returned on `InventoryMovementResponse` — resolve it from cached `GET /api/v1/inventory/resources` or `GET /api/v1/inventory/resources/{resource_id}`.
- **Sorting & pagination:** Fixed `created_at DESC, id ASC`. `limit` (`1–100`, default `20`), `offset` (`>= 0`, default `0`). Excludes internal `idempotency_key`.

**Illustrative `GET /api/v1/inventory/movements` response:**
```json
{
  "items": [
    {
      "id": "88888888-8888-4888-8888-888888888888",
      "resource_id": "33333333-3333-4333-8333-333333333333",
      "resource_type": "consumable",
      "asset_id": null,
      "movement_type": "loss_write_off",
      "quantity": "1.250",
      "on_hand_before": "10.500",
      "on_hand_after": "9.250",
      "reserved_before": "0.000",
      "reserved_after": "0.000",
      "allocated_before": "0.000",
      "allocated_after": "0.000",
      "unavailable_before": "0.000",
      "unavailable_after": "0.000",
      "actor_id": "77777777-7777-4777-8777-777777777777",
      "reason": "Damaged spool discarded after inspection",
      "reference_type": null,
      "reference_id": null,
      "resource_name": "PLA Filament Black 1.75mm",
      "resource_sku": "PLA-BLK-175",
      "asset_tag": null,
      "actor_name": "Lab Administrator",
      "created_at": "2026-12-28T07:10:00Z"
    }
  ],
  "total": 1,
  "limit": 20,
  "offset": 0
}
```

### 5.4 Stock Classification vs. Replenishment (W16)

**Availability formula** (`backend/app/services/inventory.py:65-67`):
`available_qty = on_hand_qty - reserved_qty - unavailable_qty`
*(Never subtract `allocated_qty` again — checked-out units are already outside `on_hand_qty`.)*

These two business concepts are **intentionally different** — do not conflate them in UI labels or metrics:

| Concept | Predicate | Zero-available resource (`available == 0`, `threshold == 5`) | Endpoints Using It | Active-Resource Scope |
| --- | --- | --- | --- | --- |
| **Inventory Classification** *(mutually exclusive)* | `out_of_stock`: `available == 0`<br>`low_stock`: `available > 0 AND available <= threshold`<br>`in_stock`: `available > threshold` | Classified as **`out_of_stock`** *(NOT `low_stock`)* | `GET /api/v1/inventory/resources` (`stock_status`, `low_stock_only`, `out_of_stock_only`); `GET /api/v1/reports/dashboard` (`low_stock_count` exclusive, `out_of_stock_count` `avail <= 0`) | `/resources`: filter via `is_active=true` explicitly (includes inactive when omitted). Dashboard: `is_active=true` only. |
| **Replenishment / Restock** *(inclusive)* | `available <= low_stock_threshold` | **Included** in replenishment (`is_low_stock = true`) | `GET /api/v1/reports/low-stock`; `GET /api/v1/intelligence/consumables/stock` (`low_stock_total` + `low_stock_only`); `POST /api/v1/intelligence/ask` restocking answers | Active resources only (`/reports/low-stock`: all resource types; `/intelligence/consumables/stock`: active `consumable` only). |

*Why the same resource can appear in both:* A consumable with `available_qty = 0.000` and `low_stock_threshold = 5.000` is **Out of Stock** for catalog classification badges and dashboard `out_of_stock_count`, **and** it still needs ordering so it is **included** in `/reports/low-stock` and `/intelligence/consumables/stock` replenishment lists. *(Edge case: when `available == 0` and `threshold == 0`, `out_of_stock` is true, `low_stock` classification is false, and replenishment `0 <= 0` is true.)*

**`LowStockItem` schema tightening (`backend/app/schemas/reporting.py:92-102`):**
On `GET /api/v1/reports/low-stock`, both **`sku: string`** and **`low_stock_threshold: string`** (`Decimal`) are **required and non-null** (alongside `id`, `name`, `resource_type`, `unit_of_measure`, `on_hand_qty`, `reserved_qty`, `unavailable_qty`, `available_qty`).

**Concrete requests for catalog metrics (no dedicated metrics endpoint exists — read `.total` independently of pagination):**
```http
GET /api/v1/inventory/resources?is_active=true&limit=1
GET /api/v1/inventory/resources?is_active=true&stock_status=out_of_stock&limit=1
GET /api/v1/inventory/resources?is_active=true&stock_status=low_stock&limit=1
GET /api/v1/inventory/resources?is_active=true&stock_status=in_stock&limit=1
```

---

## 6. Exact Numerical Rules & Inventory Revision (W18 / INV-002)

Source files: `backend/app/services/inventory_numbers.py`, `backend/app/services/inventory.py:164-195`, `backend/app/services/idempotency.py:37-77`, `backend/app/models/catalog.py:124-215`.

- **Storage type:** PostgreSQL `NUMERIC(14,3)` for all resource counters, thresholds, and movement quantities/snapshots.
- **Range:** `[-99999999999.999, 99999999999.999]` (maximum absolute value **`99999999999.999`**; maximum non-negative integer representable **`99999999999`**).
- **JSON wire format:** Pydantic v2 serializes `Decimal` responses as **exact decimal strings** (e.g., `"10.500"`). Request schemas accept decimal strings (strongly recommended) or JSON numbers — **frontend must use exact decimal strings and never perform JavaScript floating-point math** on quantities.
- **Precision & rounding:** Finite values only; **at most 3 significant fractional places** after removing trailing zeros. **Zero silent rounding** on new mutations (`Context(prec=14)` exact check).
- **Prospective balance check:** Sums/differences (`on_hand_before + on_hand_delta`, `reserved + unavailable <= on_hand`, non-negativity, `register_asset` pre-insert `on_hand + 1`) are validated with `Context(prec=15)` before persisting; overflow returns `422 VALIDATION_ERROR` and rolls back.
- **Non-consumables (`asset`, `reusable_tool`):** Integer values only for all quantities, deltas, physical counts, and `low_stock_threshold`.
- **Zero threshold:** `"0"` / `"0.000"` is valid for all resource types.

| Input Value | Numerical Validity | Operation-Specific Notes |
| --- | --- | --- |
| `"0"` / `0` | Valid (`"0.000"`) | Valid for `low_stock_threshold` and `counted_quantity`; **rejected (`422`)** for `receipts` (`>0`) and `adjustments` (`!=0`). |
| `"1.234"` | Valid (`"1.234"`) | Valid for `consumable`; **rejected (`422`)** for `asset`/`reusable_tool` (fractional). |
| `"1.2340"` | Valid (`"1.234"`) | Trailing zero stripped; equivalent to `"1.234"`. |
| `"10.5000"` | Valid (`"10.500"`) | Trailing zero stripped; equivalent to `"10.500"`. |
| `"1.2345"` | **Invalid (`422`)** | >3 significant fractional places; **no silent rounding**. |
| `"99999999999.999"` | Valid (max bound) | Valid only if resulting balance does not exceed `99999999999.999` (e.g., adding `0.001` fails `422`). |
| `"100000000000"` | **Invalid (`422`)** | Exceeds `NUMERIC(14,3)` upper bound (`99999999999` max integer). |
| `"NaN"` | **Invalid (`422`)** | Non-finite value rejected. |
| `"Infinity"` | **Invalid (`422`)** | Non-finite value rejected. |
| `"1.5"` on `asset` / `reusable_tool` | Numerically valid; **operation-invalid (`422`)** | Non-consumables require integer `low_stock_threshold`; new aggregate quantities/adjustments/counts are prohibited (`422 VALIDATION_ERROR`). |

*(Exact-zero normalization, N1-02: exact zero physical counts submitted as `"0"`, `"0.000"`, `"-0"`, `"-0.0"`, or `"-0.000"` canonicalize to `"0.000"` for new idempotency fingerprints; historical `"-0.000"` fingerprints remain replay-compatible — see §8.3. Frontend should normalize `-0` to `"0"` before submitting, without rewriting historical stored snapshots.)*

### Inventory Revision (`inventory_revision` / `expected_revision` — Phase 4.8.3D)
- **Wire format and range.** Responses serialize the BIGINT-backed revision as an ASCII decimal string. Submit ASCII decimal strings (for example, `"0"` or `"12"`). The supported range is inclusive from `0` to `9223372036854775807`. Keep exact strings or use `BigInt` when comparing revisions in JavaScript.
- **Increments.** Each committed counter-changing movement increments the revision once in `InventoryService.apply_movement()`. Metadata edits, lifecycle toggles, zero-difference counts, rollbacks and exact replays leave the revision unchanged.

| Stage | Behavior |
| --- | --- |
| Raw JSON decoding | Runs before security dependencies. The tested incomplete JSON produces `422 VALIDATION_ERROR` with a `json_invalid` detail entry. A bare JSON integer token over the interpreter limit can fail in the decoder with a generic `400` before schema validation. This second behavior is source-derived and has no runtime verification in the revision suite. See §7.3. |
| Pydantic request coercion | Receipt and adjustment use `int \| str \| None = None` and accept omission or explicit `null`. Physical count uses `int \| str` and requires a non-null field. The unchanged lax union can coerce JSON booleans and integral JSON numbers such as `true` and `1.0` to integer `1` before the parser. Tests that call the parser directly with a boolean establish parser behavior only. |
| `parse_revision()` | Validates the parsed value when supplied, and always on physical counts. Accepts non-boolean integers and trimmed strings of Unicode decimal digits within range. Arabic-Indic and fullwidth digits, mixed decimal digits, leading zeros and surrounding whitespace remain compatible. Rejects direct booleans, negative values, malformed or fractional strings such as `"1.0"`, and unsupported numeric characters such as superscript `²`. It checks the configured interpreter digit limit, including zero padding when that limit is enabled, and converts at most 19 significant digits before the BIGINT bounds check. Parser failures map to `422 VALIDATION_ERROR` before durable lookup or business writes. |
| Canonical lookup and current-state check | The fingerprint keeps the same canonical ASCII revision string or optional `null`. After authorization, an exact committed hit returns the stored response with `replayed: true` before current-state checks. On a new eligible attempt with a valid stale revision, the locked comparison yields `409 STALE_INVENTORY_REVISION`. |

On a stale response, re-fetch `GET /api/v1/inventory/resources/{resource_id}`, show the current `on_hand_qty` and `inventory_revision`, and require deliberate review (including a new observation for a physical count). A changed payload requires a new key once any earlier uncertain attempt has been reconciled under §9.

Source references: `backend/app/schemas/workflows.py:297–328`, `backend/app/services/idempotency.py:64–93`, `backend/app/api/inventory.py:554–600, 659–706, 766–806`, and `tests/backend/test_inventory_revision_validation.py:142–276`.

---

## 7. Stable Error Contract (14 Candidate W04 Codes)

Source files: `backend/app/services/errors.py`, `backend/app/api/deps.py`, `backend/app/api/inventory.py:89-133`, `backend/app/application.py:115-142`.

**Scope:** Candidate W04 `code` fields apply **only** on paths matching `/api/v1/inventory` or `/api/v1/inventory/*`. **Do not assume every `409` or every non-inventory route carries `code`** (generic `IntegrityError` outside `_DUPLICATE_IDENTIFIER_CONSTRAINTS` returns `409` without `code`). Unknown/missing codes must fall back safely using HTTP status and `detail`.

### 7.1 Complete 14-Code Registry

| Code | HTTP | Trigger | Representative Actual `detail` | Recommended Frontend Handling | Fresh State / User Intervention |
| --- | --- | --- | --- | --- | --- |
| `STALE_INVENTORY_REVISION` | `409` | `expected_revision` != current `inventory_revision` | `"Stale inventory_revision: expected 2, current 3."` | Warn of concurrent stock change; offer reload of current resource | **Yes** (refetch + review + new key for revised payload) |
| `IDEMPOTENCY_KEY_REUSED` | `409` | Same `(actor_id, operation, key)` with different target or payload hash (including W11 target mismatch) | `"Idempotency key 'k1' was already used for a different target or payload on operation 'stock_receipt'."` | Block mutation; inspect/resolve prior operation | **Yes** (user decision; never silently overwrite key) |
| `LEGACY_RECONCILIATION_REQUIRED` | `409` | Pre-durable ledger evidence exists without a provable durable result | `"Original inventory result is unavailable. Reconcile before retrying."` | Keep handle unresolved; link to read-only audit/movement review | **Yes** (admin review; no automatic retry) |
| `INACTIVE_RESOURCE` | `409` | Receipt, `consumable_adjustment`, or asset registration on inactive resource | `"Resource '<id>' is inactive; 'stock_receipt' is blocked. Use physical counts, admin_correction, or loss_write_off for reconciliation."` | Disable ordinary ops; indicate controlled reconciliation options | **Yes** (reactivate or switch op) |
| `LIFECYCLE_CONFLICT` | `409` | Invalid status/condition/bookability transition, retiring non-available or committed asset, editing terminal asset, inactive category on resource create/update/reactivate, corrupt cycle on reactivate | `"Asset '<id>' in status 'allocated' cannot be retired. Only 'available' assets may be retired."` | Show domain constraint clearly; refresh record state | **Yes** (resolve blocker / refresh) |
| `INSUFFICIENT_STOCK` | `409` | Resulting `on_hand_qty < 0` or `reserved_qty + unavailable_qty > on_hand_qty` | `"Resulting reserved_qty + unavailable_qty exceeds on_hand_qty."` | Show current balance breakdown; prevent blind retry | **Yes** (refresh stock + adjust qty) |
| `DUPLICATE_IDENTIFIER` | `409` | Duplicate SKU, `asset_tag`, `serial_number`, or category `slug` (pre-check or SQLSTATE `23505` on allowlisted constraints only) | `"Resource with SKU 'PLA-1' already exists."` *(race fallback: `"Resource conflicts with an existing record."`)* | Highlight duplicate-identifier error; **do not expect structured field metadata** | **Yes** (user edits identifier) |
| `CATEGORY_DEPENDENCY` | `409` | Deactivating category with active children/resources, or attaching/reactivating under inactive ancestor | `"Category '<id>' cannot be deactivated while active resources depend on it."` | List/link user to dependent children/resources | **Yes** (resolve hierarchy first) |
| `UNIT_IMMUTABLE` | `409` | Changing `unit_of_measure` after ≥1 movement exists | `"unit_of_measure cannot be changed after inventory movements have been recorded for this resource."` | Lock unit input after movements; explain why | **Yes** (revert field) |
| `CATEGORY_CYCLE` | `422` | Self-parent or ancestor cycle on `PATCH /categories/{id}/parent` | `"Setting this parent would create a cycle in the category hierarchy."` | Show hierarchy validation error on parent picker | **Yes** (pick valid parent) |
| `VALIDATION_ERROR` | `422` | Service validation error OR FastAPI/Pydantic schema error (incl. W18 bounds, bad headers, naive timestamps, bad sort/filter) | String `"quantity supports at most 3 decimal places."` **OR** FastAPI validation array (see 7.2) | Map `loc` paths on array shape; show message on string shape | **Yes** (fix input) |
| `PERMISSION_DENIED` | `403` | Caller lacks required permission (e.g. missing `inventory.read`, `inventory.manage`, or `inventory.browse`) | `"Insufficient permissions."` | Show access-denied state; hide controls proactively via `/auth/me` | **Yes** (role change by admin) |
| `CSRF_INVALID` | `403` | Missing or mismatched `X-CSRF-Token` | `"Missing CSRF token."` / `"Invalid CSRF token."` | Call `GET /api/v1/auth/csrf` once and let user retry deliberately | Refetch CSRF token *(do not blind-replay uncertain mutations)* |
| `ORIGIN_REJECTED` | `403` | `Origin` header **present** and empty, `"null"`, or not in `effective_allowed_origins` *(missing `Origin` passes through to auth/CSRF/permission checks)* | `"Origin not allowed."` | Treat as deployment/hostname config error (check `localhost` vs `127.0.0.1`) | Config fix |

**No fake duplicate-identifier field metadata:** `DUPLICATE_IDENTIFIER` returns only `{"detail": "...", "code": "DUPLICATE_IDENTIFIER"}`. The backend intentionally omits constraint names and structured field keys. Do not parse `detail` text as an authoritative API contract for field mapping.

### 7.2 Both Response Shapes (Illustrative JSON)

Shape A — Coded service / HTTP exception (detail is a string)

```json
{
  "detail": "Stale inventory_revision: expected 2, current 3.",
  "code": "STALE_INVENTORY_REVISION"
}
```

Shape B — FastAPI / Pydantic RequestValidationError under /api/v1/inventory/* (detail is an array)

```json
{
  "detail": [
    {
      "type": "greater_than",
      "loc": ["body", "quantity"],
      "msg": "Input should be greater than 0",
      "input": "0",
      "ctx": {
        "gt": 0
      }
    }
  ],
  "code": "VALIDATION_ERROR"
}
```

### 7.3 Status Codes Without W04 `code`, Parsing & Dependency Precedence

- **`401` (exact detail messages vary — match HTTP status and session state, NOT prose):**
  - Missing session cookie (`backend/app/api/deps.py:56-60`): `{"detail": "Authentication required."}`
  - Unknown, revoked, idle-expired, or absolute-expired session (`backend/app/services/auth.py:109-125`, `deps.py:68-72`): `{"detail": "Invalid or expired session."}`
  - Missing or deactivated user owning a valid session (`deps.py:84-95`): revokes the session (`reason="inactive_user"`), commits an `auth.logout` audit record, and returns `{"detail": "Invalid or expired session."}`
- `404` — Resource, category, asset, or active catalog item not found (`{"detail": "..."}`).
- `429` — Login rate limiting (not emitted on inventory routes).
- `500` / `502` / `503` / `504` — Unexpected server or proxy failures (no W04 `code`; FastAPI application responses on the W11 outcome route still emit `Cache-Control: no-store` — see Section 9).
- **W11 target mismatch vs. mutation conflicts:** On read-only `GET /api/v1/inventory/operations/{operation}/outcome`, `409 IDEMPOTENCY_KEY_REUSED` means the queried `target_id` does not match the stored durable record for `(actor_id, operation, key)` — it is a read-only lookup error and does not mutate state or conflict with a live transaction. On the 5 mutation endpoints, `409` conflicts (`IDEMPOTENCY_KEY_REUSED`, `STALE_INVENTORY_REVISION`, `INACTIVE_RESOURCE`, `LIFECYCLE_CONFLICT`, `INSUFFICIENT_STOCK`, `DUPLICATE_IDENTIFIER`, `LEGACY_RECONCILIATION_REQUIRED`) reject the submitted mutation attempt.
- **Transport parsing vs. dependency/body validation precedence (Phase 4.8.3D verified on `receipts`, `adjustments`, and `physical-counts`):**
  1. **Raw JSON decoding precedes session resolution.** The tested incomplete JSON body raises `JSONDecodeError` and returns `422 VALIDATION_ERROR` with `detail[0].type == "json_invalid"`, even without authentication (`tests/backend/test_inventory_revision_validation.py:257–266`). A bare JSON integer token exceeding the interpreter’s enabled conversion limit can raise a different decoder exception. Source inspection shows that FastAPI’s generic body-parsing branch maps it to `400` with `{"detail":"There was an error parsing the body"}`. This is based on the installed Starlette decoder call (`starlette/requests.py:266–269`) and FastAPI exception mapping (`fastapi/routing.py:496–523`). That edge has no runtime verification in the revision suite. See §6 for overlong quoted revisions.
  2. **Syntactically valid parsed JSON → FastAPI dependencies run before Pydantic body-field validation:**
     - `require_csrf` depends on `get_current_session` (`401` on missing/invalid/expired cookie) → `validate_origin_header` (`403 ORIGIN_REJECTED`) → `X-CSRF-Token` check (`403 CSRF_INVALID`). Verified on all three stock routes: parsed JSON with an invalid `expected_revision` and missing CSRF returns **`403 CSRF_INVALID`** (`test_inventory_revision_validation.py:272-276`).
     - `require_permission(PERM_INVENTORY_READ)` and `require_permission(PERM_INVENTORY_MANAGE)` depend on `get_current_user` (which checks active user, revokes+audits inactive users as `401`, and enforces `403 PERMISSION_DENIED`).
  3. **Pydantic field/header validation** (`422 VALIDATION_ERROR` array) → **Handler service logic** (`parse_revision`, key/target/hash lookup → `422` / `409 IDEMPOTENCY_KEY_REUSED` / `200` replay → legacy barrier `409 LEGACY_RECONCILIATION_REQUIRED` → domain locks & rules `404` / `409` / `422`).
  - *Scope note:* Malformed-JSON and CSRF-precedence runtime unit evidence above covers `receipts`, `adjustments`, and `physical-counts`; do not generalize beyond supporting FastAPI source and evidence.
- **Uncertainty warning:** Network failures, aborts, timeouts, and unexpected `5xx` responses do **not** prove the mutation failed to commit. **A rejection of this attempt does not resolve an earlier uncertain attempt** (e.g., a later `409 STALE_INVENTORY_REVISION` or `422` does not prove a prior timed-out attempt failed to commit). Use W11 outcome recovery (Section 9) before taking further action.

---

## 8. Idempotency Contract (W10)

Source files: `backend/app/services/idempotency.py`, `backend/app/api/inventory.py:520-851, 1218-1464`, `backend/app/models/inventory.py:173-257`.

### 8.1 Supported Operations & Target Mapping

| Operation ID | Endpoint | `target_type` | `target_id` | New Status | Replay Status |
| --- | --- | --- | --- | --- | --- |
| `stock_receipt` | `POST /api/v1/inventory/resources/{resource_id}/receipts` | `"resource"` | `resource_id` | `201` | `200` (`replayed: true`) |
| `stock_adjustment` | `POST /api/v1/inventory/resources/{resource_id}/adjustments` | `"resource"` | `resource_id` | `201` | `200` (`replayed: true`) |
| `physical_count` | `POST /api/v1/inventory/resources/{resource_id}/physical-counts` | `"resource"` | `resource_id` | `201` (adj) / `200` (zero-diff) | `200` (`replayed: true`) |
| `asset_register` | `POST /api/v1/inventory/resources/{resource_id}/assets` | `"resource"` | `resource_id` | `201` | `200` (`replayed: true`) |
| `asset_retire` | `POST /api/v1/inventory/assets/{asset_id}/retire` | `"resource_asset"` | `asset_id` | `200` | `200` (`replayed: true`) |

### 8.2 Key Rules, Scoping & Behavior

- **Transport:** Supply **one** `Idempotency-Key` HTTP header (strongly preferred) **or** legacy JSON body `idempotency_key`. At least one is required (`422 VALIDATION_ERROR`). If **both** are supplied, they must match after trimming (`422 VALIDATION_ERROR` otherwise).
- **Normalization & limits (`idempotency.py:80-106`):** Trimmed leading/trailing whitespace; **case-sensitive** (`"Key-A"` != `"key-a"`); **1–128 characters** (checked before trimming); **no commas** (`422`); **no repeated headers** (`max_length=1` → `422` validation array on mutations; `422` string on W11 outcome route).
- **Durability & scope:** Persisted atomically inside the same PostgreSQL transaction as the business mutation in `idempotency_records`, keyed uniquely by **`(actor_id, operation, idempotency_key)`**. Same key used by a different user or on a different operation is isolated.
- **Target & fingerprint matching:** SHA-256 hex digest over sorted canonical JSON of validated inputs (`target`, canonical 3-decimal quantities, trimmed `reason`, normalized `expected_revision` string/`null`, trimmed optional refs/asset metadata). Same `(actor_id, operation, key)` with a different `target_type`, `target_id`, or `request_hash` raises **`409 IDEMPOTENCY_KEY_REUSED`**.
- **Exact replay:** Always returns HTTP **`200`** with the stored response body and **`"replayed": true`**, without re-executing business logic, modifying stock, bumping `inventory_revision`, or emitting new audit logs.
- **Concurrent duplicate submissions & prospective-overflow recovery (N1-01):** A losing concurrent request rolls back on lock/unique conflict — and, for `stock_receipt` and `stock_adjustment`, also on narrow `InventoryBalanceBoundsError` when a prospective resulting balance overflows after the winner commits (`backend/app/services/inventory.py:189-198`, `backend/app/api/inventory.py:522-547`) — then re-checks `lookup_idempotency_record()` after rollback with exact `(actor_id, operation, idempotency_key, target_type, target_id, request_hash)` scope (preserving auth, legacy barrier, revision, lifecycle, and atomicity rules). An exact committed match returns **`200` with the original stored snapshot and `"replayed": true`**; a mismatched payload or target returns **`409 IDEMPOTENCY_KEY_REUSED`**; a genuinely fresh-key prospective overflow returns **`422 VALIDATION_ERROR`** with no redundant rollback. **Do not** assume arbitrary validation errors trigger durable recovery or that a rejected retry proves an earlier uncertain attempt failed — use W11 outcome recovery (§9).
- **Legacy ledger barrier:** If no durable record exists but `inventory_movements` contains matching unlinked actor-scoped/unscoped legacy key evidence (excluding movements already owned by a different durable record), the server refuses with **`409 LEGACY_RECONCILIATION_REQUIRED`**.
- **Long-key behavior (>100 chars ledger column):** `idempotency_records.idempotency_key` stores full keys up to **128 chars**. Because `inventory_movements.idempotency_key` is `VARCHAR(100)`, formatted ledger keys longer than 100 chars (including the full 32-char `actor_id.hex` prefix) omit `inventory_movements.idempotency_key` (`None`) while **still** enforcing full durable idempotency via `idempotency_records` (never truncated!).
- **Retention:** **Indefinite MVP retention** (`expires_at` is always `null`; no automatic expiry or deletion). No future retention/pruning policy has been approved.

### 8.3 Signed-Zero Equivalence & Historical Rounded Replay Compatibility (W18 / N1-02)

- **Exact-zero physical count equivalence (N1-02):** Exact zero inputs `"0"`, `"0.000"`, `"-0"`, `"-0.0"`, and `"-0.000"` are equivalent (`backend/app/api/inventory.py:777-799`). New exact-zero `physical_count` fingerprints canonicalize to **`"0.000"`**. Historical `"-0.000"` fingerprints remain eligible for replay (`lookup_idempotency_record(..., legacy_zero_request_hash=...)`, `idempotency.py:133-162`) only when **actor, operation, idempotency key, target, `expected_revision`, `reason`, and all other bound attributes match**. Nonzero changed payloads remain `409 IDEMPOTENCY_KEY_REUSED`, and no alternate hashes exist beyond this accepted equivalence. Original stored response snapshots remain **unchanged** (including any historical signed-zero text); W11 returns the original stored status and response. **Do not** instruct the frontend to rewrite historical snapshots.
- **Historical rounded-payload compatibility (W18):** For SHA-256 fingerprint compatibility with pre-W18 records, `format_decimal_3()` (`idempotency.py:37-58`) preserves the original `Context(prec=28)` normalization **before** durable lookup. Rarely, distinct raw decimal strings (e.g., `"0.000"` vs `"1E-1000030"`) can hash identically and replay an **already-committed** operation's original snapshot (`200`, `replayed: true`). Any **genuinely new** mutation with an invalid quantity is rejected by strict W18 `normalize_inventory_quantity()` (`422 VALIDATION_ERROR`) and records no movement/idempotency row. **This is compatibility behavior only, not a supported input strategy** — clients must always submit valid exact quantities with at most 3 fractional places.

---

## 9. Operation Outcome Recovery (W11)

Source files: `backend/app/api/inventory.py:1465-1498`, `backend/app/services/idempotency.py:296-360`, `backend/app/schemas/workflows.py:524-538`, `backend/app/application.py:44-71, 125-149`.

**Exact continuous route:**
`GET /api/v1/inventory/operations/{operation}/outcome`

- **Required query param:** `target_id` (UUID: `resource_id` for `stock_receipt`, `stock_adjustment`, `physical_count`, `asset_register`; `asset_id` for `asset_retire`).
- **Required header:** **Exactly one** `Idempotency-Key` header (1–128 chars, trimmed, no commas; body keys are ignored on `GET`).
- **Auth & permissions:** Session + `inventory.read` + `inventory.manage` (no CSRF required because it is `GET`).
- **Actor scoping:** Queries strictly `actor_id == current_user.id`. Another actor's key returns `unknown` (unless the current actor also has unlinked legacy evidence).
- **Target check (read-only lookup error vs. mutation conflict):** If a durable record exists for `(actor_id, operation, key)` with a different `target_type`/`target_id`, returns **`409 IDEMPOTENCY_KEY_REUSED`** with `Cache-Control: no-store` from FastAPI. This lookup mismatch is distinct from mutation `409` conflicts and never mutates state.
- **Caching (`Cache-Control: no-store` scope):** All **FastAPI application responses** on this route carry `Cache-Control: no-store`, including `422` validation errors and unexpected `500` errors (enforced by `_OutcomeRecoveryNoStoreASGI` wrapping `ServerErrorMiddleware` and `_inventory_validation_exception_handler`, `backend/app/application.py:44-71, 125-149`). This guarantee covers FastAPI application responses only — external reverse proxies, CDNs, or network gateways must be configured separately if deployed.
- **No active target requirement & side-effect scope:** Does not require the target resource/asset to exist or be active. A **successful** W11 outcome lookup does **not** mutate inventory counters, revisions, movements, durable `idempotency_records`, or **business** audit records. Separately, **authentication dependencies** (`get_current_session` / `get_current_user`, `backend/app/api/deps.py:55-96`) may update `user_sessions.last_activity_at` (throttled every `5 min`) or, if the user owning a valid session is missing or deactivated, revoke the session and **commit an `auth.logout` audit record** (`reason="inactive_user"`) before returning `401`.

### 9.1 Exact 6-Field Response (`OperationOutcomeResponse`)

Fields: `operation`, `outcome`, `target_type`, `target_id`, `original_status`, `original_response`.
**There is NO outer `replayed` field** on `OperationOutcomeResponse` (any `replayed` flag inside `original_response` is the stored original mutation value, `false`).

| `outcome` | `target_type` | `target_id` | `original_status` | `original_response` |
| --- | --- | --- | --- | --- |
| `"committed"` | `"resource"` or `"resource_asset"` | UUID | Original 2xx int (`200` or `201`) | Stored JSON response body of the original mutation |
| `"unknown"` | `null` | `null` | `null` | `null` |
| `"legacy_reconciliation_required"` | `null` | `null` | `null` | `null` |

### 9.2 Complete Illustrative JSON Examples

1. outcome = "committed" (e.g., GET /api/v1/inventory/operations/stock_receipt/outcome?target_id=33333333-3333-4333-8333-333333333333)

```json
{
  "operation": "stock_receipt",
  "outcome": "committed",
  "target_type": "resource",
  "target_id": "33333333-3333-4333-8333-333333333333",
  "original_status": 201,
  "original_response": {
    "resource": {
      "id": "33333333-3333-4333-8333-333333333333",
      "category_id": "22222222-2222-4222-8222-222222222222",
      "name": "PLA Filament Black 1.75mm",
      "sku": "PLA-BLK-175",
      "description": "Standard 1 kg spool",
      "resource_type": "consumable",
      "usage_mode": "take_away",
      "unit_of_measure": "kg",
      "location": "Cabinet A-2",
      "on_hand_qty": "10.500",
      "reserved_qty": "0.000",
      "allocated_qty": "0.000",
      "unavailable_qty": "0.000",
      "available_qty": "10.500",
      "low_stock_threshold": "5.000",
      "inventory_revision": "1",
      "requires_approval": true,
      "is_active": true,
      "created_at": "2026-12-28T07:00:00Z",
      "updated_at": "2026-12-28T07:08:00Z"
    },
    "movement": {
      "id": "99999999-9999-4999-8999-999999999999",
      "resource_id": "33333333-3333-4333-8333-333333333333",
      "resource_type": "consumable",
      "asset_id": null,
      "movement_type": "stock_receipt",
      "quantity": "10.500",
      "on_hand_before": "0.000",
      "on_hand_after": "10.500",
      "reserved_before": "0.000",
      "reserved_after": "0.000",
      "allocated_before": "0.000",
      "allocated_after": "0.000",
      "unavailable_before": "0.000",
      "unavailable_after": "0.000",
      "actor_id": "77777777-7777-4777-8777-777777777777",
      "reason": "PO-4821 delivery",
      "reference_type": null,
      "reference_id": null,
      "resource_name": null,
      "resource_sku": null,
      "asset_tag": null,
      "actor_name": null,
      "created_at": "2026-12-28T07:08:00Z"
    },
    "replayed": false
  }
}
```

2. outcome = "unknown"

```json
{
  "operation": "stock_receipt",
  "outcome": "unknown",
  "target_type": null,
  "target_id": null,
  "original_status": null,
  "original_response": null
}
```

3. outcome = "legacy_reconciliation_required"

```json
{
  "operation": "stock_receipt",
  "outcome": "legacy_reconciliation_required",
  "target_type": null,
  "target_id": null,
  "original_status": null,
  "original_response": null
}
```

### 9.3 What `unknown` Means & Frontend Recovery Rules

**`unknown` is NOT proof of failure.** It can mean any of:
1. The request never reached the backend.
2. The operation is still in flight on the server/DB.
3. The operation rolled back before committing.
4. No durable result is currently visible to this actor.

**Accepted frontend recovery storage namespace (v2):**
```text
makerspace.inventory.recovery.v2.env-<hexEnvironment>.api-<hexApi>.actor-<hexActor>.<operation>.target-<hexTarget>
```
- **Encoding:** Deterministic lowercase UTF-8 hexadecimal encoding of the environment ID, normalized API base URL, actor UUID, and target UUID.
- **Environment variable:** `NEXT_PUBLIC_RECOVERY_ENVIRONMENT_ID` (initial approved integration dataset identity: **`makerspace-v2-local-integration`**).
- **Dataset identity lifecycle:** Keep the identity stable across normal server restarts and non-destructive migrations. Assign a **new unique dataset identity** whenever replacing or destructively resetting the database so unresolved recovery handles are never inherited into a different dataset.
- **v1 preservation (F8 — jointly accepted fail-closed MVP policy):** Existing v1 recovery records remain preserved untouched without automatic deletion, migration, or reassignment. Actor-wide blocking when legacy v1 records exist is retained fail-closed for MVP; live frontend UI acceptance remains pending.
- **Strict 5-field semantic recovery handle:** Persist **only** `{ actor_id, operation, target_type, target_id, idempotency_key }` **before** dispatching any of the 5 mutations. Namespace metadata lives solely in the storage key and does **not** expand the backend W11 recovery payload. **Never** persist request/response payloads, notes, credentials, cookies, or CSRF tokens in recovery storage.
- **Session & permission gate first:** After reload or navigation, **restore session (`GET /api/v1/auth/me`), confirm `actor_id` matches the authenticated user, and verify both `inventory.read` and `inventory.manage`** before surfacing handles or calling `GET /api/v1/inventory/operations/{operation}/outcome`. Never display, query, or clear another actor's handle.
- **Fail closed on storage or lookup failure:** If recovery storage read/write fails **or** outcome lookup fails (network error, `5xx`, `403`, `409` target mismatch), **block conflicting submissions** on that target/operation until resolved.
- Retain unresolved handles across page reloads.
- **Never** automatically retry the mutation, **never** generate a replacement `Idempotency-Key` for an unresolved operation, and **do not treat this document as authorizing manual replay**.
- On `committed`: display the stored `original_response`, clear the handle, and **separately refresh current resource/asset data** (`GET /resources/{id}` or `GET /assets/{id}`) because newer operations may have occurred since.
- On `unknown`: keep the handle **unresolved** and offer authorized read-only checks (`GET /movements`, `GET /audit-logs`); no automatic retry, replacement key, or implied manual replay authorization.
- On `legacy_reconciliation_required`: keep the handle **unresolved** and direct authorized staff to read-only investigation (Section 10); no automatic retry, replacement key, or implied manual replay authorization.

---

## 10. Legacy Reconciliation Guidance

There is **no** reconciliation write endpoint, **no** override flag, and **no** frontend repair flow. Use only these **authorized, read-only** investigation endpoints:

| Route | Permission | Implemented Filters (exact) | Evidence Returned | Limitations |
| --- | --- | --- | --- | --- |
| `GET /api/v1/inventory/movements` | `inventory.read` | `limit`, `offset`, `resource_id`, `asset_id`, `movement_type`, `actor_id`, `from_time` (tz-aware), `to_time` (tz-aware), `reference_type` + `reference_id` (paired), `q` (`name`/`sku`/`asset_tag`/`reason`) | Actor (`actor_id`, `actor_name`), target (`resource_id`, `asset_id`, `asset_tag`), `movement_type`, `quantity`, 8 before/after snapshots, `reason`, `reference_type`/`reference_id`, `created_at` | **Excludes `idempotency_key`**. Zero-diff physical counts create no movement row. |
| `GET /api/v1/audit-logs` | `audit.read` | `limit`, `offset`, `actor_id`, `action` (exact), `entity_type` (exact), `entity_id`, `from_time`, `to_time` | `actor_id`, `action`, `entity_type`, `entity_id`, `before_data`, `after_data`, `metadata`, `reason`, `correlation_id`, `created_at` | **No `q` text search, no `reason` filter, no `correlation_id` filter**, no tz-awareness check on timestamps. `asset.registered`/`asset.retired` leave top-level `reason` `null` (check `after_data.reason` for retire). |

- **Read-only investigation vs. definitive reconciliation:** Checking these two endpoints only gathers forensic evidence — it does **not** resolve the durable barrier or prove a historical response payload.
- **Strictly prohibited workarounds:** Do **not** reconstruct a fake `original_response`, add a frontend "mark resolved" override, perform manual DB edits, perform automatic retries, imply manual replay authorization, or substitute a fresh `Idempotency-Key` to bypass `LEGACY_RECONCILIATION_REQUIRED`.
- **Inconclusive cases:** Leave the handle **unresolved** and escalate to an administrator/backend operator.

---

## 11. Security, Authentication, CSRF & Inventory Permission Matrix

Source files: `backend/app/api/deps.py`, `backend/app/core/permissions.py`, `backend/app/core/config.py`, `backend/app/application.py:101-113`.

- **Authentication:** Opaque HttpOnly session cookie (`ms_session` in development/test; `ms_integration_session` in the isolated local integration environment; `__Host-ms_session` in production with `Secure=true`). Idle timeout `60 min` (sliding update every `5 min` throttle); absolute max `24 hr`.
- **CSRF token:** Acquired from `POST /api/v1/auth/login` response (`csrf_token`) and restored after reload via `GET /api/v1/auth/csrf` (stable session-bound synchronizer token). Send in **`X-CSRF-Token`** on every `POST`, `PATCH`, `PUT`, `DELETE` (except `login`). Never store session or CSRF tokens in `localStorage`.
- **Origin & CORS (`backend/app/application.py:101-113`, `backend/app/api/deps.py:35-46, 99-112`):** `CORSMiddleware` uses `allow_credentials=True`, explicit `ALLOWED_ORIGINS` (never `*`; production requires `https://`), `allow_methods=["GET","POST","PUT","PATCH","DELETE","OPTIONS"]`, and `allow_headers=["Content-Type","X-CSRF-Token","X-Correlation-ID","Idempotency-Key"]`. Every fetch must include **`credentials: "include"`**.
  - **F9 — Do NOT send an authored `Cache-Control` request header:** In Starlette `1.11.2`, `SAFELISTED_HEADERS` is `["Accept", "Accept-Language", "Content-Language", "Content-Type"]`, and `Cache-Control` is **not** in `allow_headers`. Sending an authored `Cache-Control` request header (e.g., on cross-origin W11 `GET /operations/{operation}/outcome`) triggers a CORS preflight that FastAPI/Starlette rejects with `400 Disallowed CORS headers`. **Proposed frontend-only resolution (supported by backend source and offline preflight probe; NOT yet implemented by Saketh):** remove the authored `Cache-Control` request header while keeping `fetch` option `cache: "no-store"`, `credentials: "include"`, a single `Idempotency-Key` header, backend response `Cache-Control: no-store`, and no application/service-worker caching. Real-browser (Chromium + WebKit) acceptance remains pending.
  - **F10 — Exact `Origin` header enforcement:** On Origin-protected routes (`POST /auth/login`, `GET /auth/csrf`, and `require_csrf`), `validate_origin_header()` inspects `Origin` **only when present** (`origin is not None`): empty, `"null"`, or non-allowlisted values return `403` (`ORIGIN_REJECTED` under `/api/v1/inventory*`, plain FastAPI `{"detail": "Origin not allowed."}` elsewhere). Missing `Origin` is permitted for compatible non-browser clients but **never** bypasses authentication, CSRF (`X-CSRF-Token`), or RBAC permissions. Browsers automatically attach `Origin` on cross-origin and state-changing requests.
- **Hostname alignment:** Frontend and backend **must** share hostname (`http://localhost:3000` ↔ `http://localhost:8000/api/v1`, or `http://127.0.0.1:3000` ↔ `http://127.0.0.1:8000/api/v1`). Do not mix `localhost` and `127.0.0.1`.
- **Flat, role-independent RBAC:** Backend always enforces live PostgreSQL permissions independently of role names. Frontend visibility gating via `/api/v1/auth/me` is UX only — never a security boundary.
- **Coordinated session recovery (avoid blanket `401` redirects):** On `401`, coordinate a single-flight session check (`GET /api/v1/auth/me`) rather than blindly redirecting on every failed call. Preserve unresolved W11 recovery handles (partitioned by `actor_id`), pause overlapping mutations while auth settles, avoid clearing pending handles or triggering redirect loops, and remember that a `401` on an interrupted mutation does not by itself prove non-commit if expiry raced with dispatch.
- **Bookkeeping & auth dependency side effects vs. business mutation:** Successful authenticated read-only endpoints (including `GET /operations/{operation}/outcome` and `GET /movements`) do not mutate business records, durable idempotency records, or business audit logs. Authentication dependencies (`backend/app/api/deps.py:55-96`) may separately update `user_sessions.last_activity_at` (throttled every `SESSION_ACTIVITY_THROTTLE_MINUTES` = `5 min`) or revoke an inactive/missing user's session and commit an `auth.logout` audit record before returning `401`.

### Inventory Permission Matrix (All 28 Inventory Endpoints)

| Action Group | Required Permission(s) | CSRF Required | Student Role Default |
| --- | --- | --- | --- |
| Student catalog browse (`GET /catalog/resources`, `/catalog/resources/{id}`, `/catalog/categories`) | `inventory.browse` | No | Intended grant *(separate explicit RBAC assignment — **not** added by `sync_permissions.py`)* |
| Admin inventory reads (`GET /resources`, `/resources/{id}`, `/resources/{id}/assets`, `/assets`, `/assets/{id}`, `/movements`, `/categories`, `/categories/{id}`) | `inventory.read` | No | No |
| Privileged asset notes (`GET /assets/{id}/admin`) | `inventory.read` **AND** `inventory.manage` | No | No |
| W11 outcome recovery (`GET /operations/{operation}/outcome`) | `inventory.read` **AND** `inventory.manage` | No | No |
| All inventory mutations (`POST`/`PATCH` resources, categories, assets, receipts, adjustments, physical-counts, deactivate/reactivate, retire) | `inventory.read` **AND** `inventory.manage` | **Yes** | No |

*(Total canonical permissions in `backend/app/core/permissions.py`: **27**. See Part II for the full list.)*

---

## 12. Local Environment & Safe Setup

Source files: `backend/pyproject.toml` (`[tool.uv] package = false`), `.env.example`, `frontend/.env.example`, `infrastructure/docker-compose.v2.yml`, `infrastructure/sql/001_test_runtime_role_template.sql`, `backend/alembic/env.py:11-56`, `backend/app/core/config.py:11-12`, `backend/app/core/database.py:66-92`, `backend/app/cli/sync_permissions.py:35`, `backend/app/cli/bootstrap_admin.py:49`.

> **Setup notice:** These instructions describe **future authorized local setup**. No startup, migration, grant, Docker command, dependency install, bootstrap, permission sync, or database connection was executed during Phase 4.8.3, 4.8.3B, or 4.8.3E.

### 12.1 Shared Prerequisites, Working Directory & Configuration Source
- **Python requirement:** `>=3.12,<3.13` (`backend/pyproject.toml:6`).
- **Dependency workflow:** `uv` (`backend/uv.lock`, `[tool.uv] package = false`). Because `package = false`, **`uv run --project backend` does NOT change the current working directory to `backend/`**, so Python module imports (`app.main:app`, `app.cli.*`) fail from the repo root unless cwd is `backend/` (e.g., `uv --directory backend run ...` or `cd backend` first).
- **Configuration source:** `backend/app/core/config.py:11-12` resolves `ENV_FILE = REPO_ROOT / ".env"` relative to `config.py` (independent of cwd), and process environment variables override `.env`.
- **Local services:** PostgreSQL 15 (`infrastructure/docker-compose.v2.yml`: container `makerspace-v2-db`, host port `127.0.0.1:${POSTGRES_PORT:-5433}:5432`). Optional local Ollama (`127.0.0.1:11434` with `nomic-embed-text` and `qwen2.5:3b`) only for RAG/AI routes.
- **Frontend env (`frontend/.env.example`):** `NEXT_PUBLIC_API_BASE_URL=http://localhost:8000/api/v1` (already includes `/api/v1`; match browser hostname `localhost` vs `127.0.0.1`).
- **Environment variable names (values kept in private `.env` — never commit or print):**
  - Runtime: `ENVIRONMENT`, `DEBUG`
  - Main DB: `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`
  - Isolated test DB: `TEST_POSTGRES_HOST`, `TEST_POSTGRES_PORT`, `TEST_POSTGRES_DB`, `TEST_POSTGRES_USER`, `TEST_POSTGRES_PASSWORD`
  - Runtime test role: `TEST_RUNTIME_POSTGRES_HOST`, `TEST_RUNTIME_POSTGRES_PORT`, `TEST_RUNTIME_POSTGRES_DB`, `TEST_RUNTIME_POSTGRES_USER`, `TEST_RUNTIME_POSTGRES_PASSWORD`
  - Session/CORS: `SESSION_IDLE_MINUTES`, `SESSION_ABSOLUTE_HOURS`, `SESSION_ACTIVITY_THROTTLE_MINUTES`, `SESSION_COOKIE_NAME`, `COOKIE_SECURE`, `COOKIE_SAMESITE`, `ALLOWED_ORIGINS`, `LOGIN_RATE_LIMIT_MAX_ATTEMPTS`, `LOGIN_RATE_LIMIT_WINDOW_SECONDS`
  - RAG/Ollama: `RAG_STORAGE_DIR`, `RAG_MAX_UPLOAD_BYTES`, `OLLAMA_BASE_URL`, `OLLAMA_EMBED_MODEL`, `OLLAMA_EMBED_DIM`, `OLLAMA_TIMEOUT_SECONDS`, `RAG_CHUNK_SIZE`, `RAG_CHUNK_OVERLAP`, `RAG_EMBED_BATCH_SIZE`, `RAG_INDEX_DIR`, `OLLAMA_GEN_MODEL`, `OLLAMA_GEN_TIMEOUT_SECONDS`, `RAG_QA_TOP_K`, `RAG_QA_MAX_CONTEXT_CHARS`, `RAG_QA_MIN_SCORE`

### 12.2 Target Selection (Source-Verified — Critical Safety Distinction)
- `backend/app/core/database.py:66-92`: `get_engine()` and `get_session_factory()` **always** bind to `settings.database_url` (`POSTGRES_*` → `127.0.0.1:5433/makerspace_v2`), **never** `settings.test_database_url`.
- `backend/app/cli/bootstrap_admin.py:49` and `backend/app/cli/sync_permissions.py:35`: both call `get_session_factory()` and accept **no** `-x target=test` option.
- **Passing `-x target=test` to Alembic does NOT configure the FastAPI server or either CLI.** Alembic (`backend/alembic/env.py:11-56`) adds `BACKEND_DIR` to `sys.path` itself, fails closed unless `-x target=test` or `-x target=main` is explicitly supplied, and rejects non-empty `sqlalchemy.url`.

### 12.3 Isolated Test Database Setup Sequence (`makerspace_v2_test` Only — No V1 or Main V2 Operations)

Follow these **7 distinct steps** in order (do **not** assume schema revision `d5e2a8c1f409` already exists on a fresh database before Step 3):

1. **Owner-authorized provisioning:** Database owner creates isolated database `makerspace_v2_test` (`127.0.0.1:5433`), owner/migration role `makerspace_v2_test_user`, and least-privilege runtime role `makerspace_v2_test_runtime` (no superuser, no `CREATEROLE`/`CREATEDB`/`BYPASSRLS`, no unintended memberships).
2. **Pre-migration target and role verification (read-only):** Verify host `127.0.0.1`, port `5433`, database `makerspace_v2_test` (never `makerspace_v2` or any V1 database), expected owner/runtime role identities, and that no non-synthetic data exists.
3. **Explicit test-target migration (working directory: repository root — root-relative Alembic command):**
   ```powershell
   uv run --project backend alembic -c backend/alembic.ini -x target=test upgrade head
   ```
   - *Config source:* `REPO_ROOT / ".env"` (`TEST_POSTGRES_*`). *DB target:* `makerspace_v2_test`. *Authorization:* test DB owner. *Precondition:* Step 2 passed.
4. **Runtime grants (after tables exist):** Apply `infrastructure/sql/001_test_runtime_role_template.sql` (replacing `<RUNTIME_PASSWORD>` privately, never in Git):
   - `SELECT, INSERT` only: `audit_logs`, `inventory_movements`, `request_reviews`, `booking_events`, `idempotency_records`.
   - `SELECT, INSERT, UPDATE`: remaining 23 application tables (including `rag_documents`, `rag_document_versions`).
   - Narrow `DELETE` exception: `user_roles` only. No privileges on `alembic_version`.
5. **Post-migration checks (read-only):** Verify Alembic revision is **`d5e2a8c1f409`**, `29` public base tables (`28` application tables + `alembic_version`), expected append-only/no-`DELETE` runtime privileges, and **zero rows across all `28` application tables** (empty synthetic-data baseline).
6. **Authorized isolated test execution:** Run approved pytest targets against `makerspace_v2_test` only.
   - **Whole-table fixture delete warning:** Some PostgreSQL integration test cleanups execute **unconditional whole-table `delete(...)` statements** via the owner test engine (e.g., `tests/integration/test_postgres_movement_ledger_apis.py:392-396` and `tests/integration/test_postgres_phase_4_2.py:1000-1005` delete all rows from `idempotency_records`, `inventory_movements`, `resource_assets`, `resources`, and `categories`). **Never** run tests against any database holding real or non-synthetic data.
7. **Post-suite safety verification (read-only):** Re-verify revision `d5e2a8c1f409`, unchanged runtime privileges, and zero rows in all `28` application tables.

- **Do NOT run `bootstrap_admin.py` or `sync_permissions.py` as part of isolated test setup** — neither CLI targets `makerspace_v2_test`.

### 12.4 Owner-Approved Main V2 Administration (Separate From Test Setup — Do Not Run Without Explicit Authorization)

| Action | Exact Command (explicit working directory!) | Working Dir | Config Source | DB Target | Authorization & Preconditions |
| --- | --- | --- | --- | --- | --- |
| **Main V2 migration** | `uv run --project backend alembic -c backend/alembic.ini -x target=main upgrade head` | **Repo root** *(root-relative)* | `REPO_ROOT / ".env"` (`POSTGRES_*`) | `makerspace_v2` (`127.0.0.1:5433`) | Explicit owner approval; backup/pre-flight check on target DB. |
| **Backend server (MVP)** | `uv --directory backend run uvicorn app.main:app --reload --workers 1 --host 127.0.0.1 --port 8000` | **`backend/`** *(via `--directory backend`)* | `REPO_ROOT / ".env"` (`POSTGRES_*`, `ALLOWED_ORIGINS`, etc.) | `makerspace_v2` | Owner approval; migration `d5e2a8c1f409` applied; single-worker MVP. |
| **Initial admin bootstrap** | `uv --directory backend run python -m app.cli.bootstrap_admin --email ... --full-name ...` | **`backend/`** *(via `--directory backend`)* | `REPO_ROOT / ".env"` (`POSTGRES_*`) | `makerspace_v2` (`get_session_factory()`) | Explicit owner approval; manual interactive password prompt; no active admin exists. **NOT test-safe.** |
| **Admin permission sync** | `uv --directory backend run python -m app.cli.sync_permissions` | **`backend/`** *(via `--directory backend`)* | `REPO_ROOT / ".env"` (`POSTGRES_*`) | `makerspace_v2` (`get_session_factory()`) | Explicit owner approval; existing `admin` role only; adds missing canonical permissions among the **27** (never touches `student`). **NOT test-safe.** |

- **Student `inventory.browse`:** `sync_permissions.py` **never modifies student or other roles**. Grant `inventory.browse` to the student role separately via controlled RBAC seeding (no role-permission mutation endpoint exists).
- **Pending source synchronization:** Because Phase 4.8.3–4.8.3N backend changes are **uncommitted locally** on `feature/phase-4-inventory-backend` (and PR #5 is unmerged), Sivaram must complete controlled commit/push/sync before Saketh runs live integration tests against it.

### 12.5 Isolated Local Integration Environment (Option B — Accepted & Verified on Windows)

Separate PostgreSQL 15 cluster dedicated exclusively to persistent frontend integration (completely isolated from `makerspace_v2` and `makerspace_v2_test` on port `5433`).

| Setting | Accepted Value |
| --- | --- |
| Frontend origin / Allowed `Origin` | `http://127.0.0.1:3000` |
| Backend bind / API base | `http://127.0.0.1:8000` / `http://127.0.0.1:8000/api/v1` |
| Session cookie | `ms_integration_session` (`HttpOnly`, `INTEGRATION_COOKIE_SECURE=false` for local HTTP) |
| Database / host | `makerspace_v2_integration` on `127.0.0.1:5434` (loopback only — no LAN exposure) |
| Compose project / container / volume | `makerspace-v2-integration` / `makerspace-v2-integration-db` / `makerspace_v2_integration_postgres_data` (`infrastructure/docker-compose.integration.yml`) |
| Alembic revision | `d5e2a8c1f409` |
| Dataset identity (`NEXT_PUBLIC_RECOVERY_ENVIRONMENT_ID`) | `makerspace-v2-local-integration` |
| Owner / migration role | `makerspace_v2_integration_user` (never retained in serving process) |
| Least-privilege runtime role | `makerspace_v2_integration_runtime` (append-only on `audit_logs`, `booking_events`, `idempotency_records`, `inventory_movements`, `request_reviews`; no `alembic_version` access) |
| Explicit target marker & guards | `APP_DB_TARGET=integration`, `--target integration`, `uv run --no-sync --no-env-file`, owner revision preflight (`verify_owner_revision`), runtime identity check in lifespan, `workers=1`, `lifespan="on"`, `reload=False`, cross-process `operator.lock` (`~/.makerspace-v2-integration/operator.lock`) |

**Portable Local Setup Sequence (Source-Supported for Saketh's macOS Machine — NOT Executed on macOS)**

> **Execution status distinction:** Provisioning, negative startup checks, `seed-auth`, Chrome CDP checks, and M.3C.2 fixture acceptance were **executed and verified on Windows**. The macOS bash/zsh instructions below are **source-supported** from `infrastructure/docker-compose.integration.yml`, `backend/alembic/env.py`, `backend/app/cli/integration.py`, and `backend/app/core/integration.py`, and have **not** been executed on macOS.

1. **Create private config directory outside repo** (`chmod 700 ~/.makerspace-v2-integration/private`; never commit or share passwords, never reuse root `.env`, remove ambient `PG*`/`DATABASE_URL`/`DB_URL`/`SQLALCHEMY_URL`/`SQLALCHEMY_DATABASE_URI`/`UV_ENV_FILE` variables):
   - Generate distinct strong local passwords (e.g. `openssl rand -base64 32`) with `chmod 600` on all files:
     - **`compose.env`** (Docker Compose **only** — must be **absent** from migration, seed, and serve commands):
       - `INTEGRATION_CLUSTER_ADMIN_PASSWORD=<generated>`
     - **`backend.env`** (exact 5-field tuples required by `backend/app/core/integration.py:72-104`):
       - Owner tuple: `INTEGRATION_POSTGRES_HOST=127.0.0.1`, `INTEGRATION_POSTGRES_PORT=5434`, `INTEGRATION_POSTGRES_DB=makerspace_v2_integration`, `INTEGRATION_POSTGRES_USER=makerspace_v2_integration_user`, `INTEGRATION_POSTGRES_PASSWORD=<generated>`
       - Runtime tuple: `INTEGRATION_RUNTIME_POSTGRES_HOST=127.0.0.1`, `INTEGRATION_RUNTIME_POSTGRES_PORT=5434`, `INTEGRATION_RUNTIME_POSTGRES_DB=makerspace_v2_integration`, `INTEGRATION_RUNTIME_POSTGRES_USER=makerspace_v2_integration_runtime`, `INTEGRATION_RUNTIME_POSTGRES_PASSWORD=<generated>`
     - **`actors.env`**: 5 distinct passwords for `int-admin`, `int-reader`, `int-student`, `int-plain`, `int-auditor`.
   - **Optional default vs. required settings (`integration.py:118-144`):** `INTEGRATION_COOKIE_SECURE` is optional (defaults to `"false"` for loopback HTTP; accepts `"true"` or `"false"`). `APP_DB_TARGET=integration`, `INTEGRATION_ALLOWED_ORIGINS='["http://127.0.0.1:3000"]'`, `INTEGRATION_DOCUMENT_STORAGE_DIR="$HOME/.makerspace-v2-integration/documents"`, and `INTEGRATION_VECTOR_INDEX_DIR="$HOME/.makerspace-v2-integration/index"` are required on `serve`.
2. **Start isolated PostgreSQL 15 container** (repo root; loopback `127.0.0.1:5434` only):
   ```sh
   docker compose -f infrastructure/docker-compose.integration.yml --env-file ~/.makerspace-v2-integration/private/compose.env up -d
   ```
3. **Provision database, roles, and private `integration_extensions` schema** as `makerspace_v2_integration_cluster_admin`:
   - Create `makerspace_v2_integration_user` and `makerspace_v2_integration_runtime` (`LOGIN`, no superuser/createdb/createrole/replication/bypassrls).
   - Create DB `makerspace_v2_integration` owned by `makerspace_v2_integration_user`.
   - Create schema `integration_extensions` (revoke `ALL` from `PUBLIC` and runtime; grant `USAGE` only to owner), install `btree_gist` inside it, and set owner DB-level `search_path = public, integration_extensions`.
4. **Migrate with explicit target** (clean shell with `APP_DB_TARGET=integration` and all 5 `INTEGRATION_POSTGRES_*` owner fields exported from `backend.env`; `INTEGRATION_CLUSTER_ADMIN_PASSWORD` **absent**, from repo root):
   ```sh
   uv run --no-sync --no-env-file --project backend alembic -c backend/alembic.ini -x target=integration upgrade d5e2a8c1f409
   ```
5. **Apply runtime grants** as `makerspace_v2_integration_user`:
   ```sh
   docker exec -i makerspace-v2-integration-db psql -U makerspace_v2_integration_user -d makerspace_v2_integration -X -v ON_ERROR_STOP=1 < infrastructure/sql/002_integration_runtime_role_template.sql
   ```
6. **Seed the 5 synthetic actors (one-shot interactive `getpass`)** (clean shell with `APP_DB_TARGET=integration` and all 5 `INTEGRATION_RUNTIME_POSTGRES_*` runtime fields only):
   ```sh
   uv --directory backend run --no-sync --no-env-file python -m app.cli.integration seed-auth --target integration
   ```
7. **Start guarded integration backend** (clean shell with `APP_DB_TARGET=integration`, both complete 5-field tuples `INTEGRATION_POSTGRES_*` and `INTEGRATION_RUNTIME_POSTGRES_*`, `INTEGRATION_ALLOWED_ORIGINS='["http://127.0.0.1:3000"]'`, optional `INTEGRATION_COOKIE_SECURE=false`, `INTEGRATION_DOCUMENT_STORAGE_DIR="$HOME/.makerspace-v2-integration/documents"`, and `INTEGRATION_VECTOR_INDEX_DIR="$HOME/.makerspace-v2-integration/index"` — owner env vars are deleted before requests are served):
   ```sh
   uv --directory backend run --no-sync --no-env-file python -m app.cli.integration serve --target integration --port 8000
   ```
8. **Health checks, safe shutdown & restart:**
   - Verify `GET http://127.0.0.1:8000/api/v1/health` → `200` and `GET http://127.0.0.1:8000/api/v1/health/db` → `200`.
   - Stop with `Ctrl+C` (releases `operator.lock` cleanly); PostgreSQL volume persists across restarts without re-seeding. (Optional read-only check before serve: `uv --directory backend run --no-sync --no-env-file python -m app.cli.integration verify-owner --target integration`.)

### 12.6 Five Synthetic Integration Actors & RBAC Matrix (`backend/app/cli/integration.py:31-37`)

| Username / Email | Role | Exact Permissions | Purpose |
| --- | --- | --- | --- |
| `int-admin@example.edu` | `admin` | All **27** canonical permissions (incl. `inventory.read`, `inventory.manage`, `reports.read`, `audit.read`) | Full inventory mutations, admin notes, W11 lookup, reports, audit |
| `int-reader@example.edu` | `integration_reader` | `inventory.read` only | Admin reads without notes, W11 (`403`), `/audit-logs` (`403`), mutations (`403`) |
| `int-student@example.edu` | `integration_student` | `inventory.browse` only | Student-safe catalog browse (`8` active resources, `4` active categories); admin routes (`403`) |
| `int-auditor@example.edu` | `integration_auditor` | `audit.read` only | Independent `/api/v1/audit-logs` access; inventory routes (`403`) |
| `int-plain@example.edu` | *(none)* | *(none)* | Authenticated baseline (`200 /auth/me`); all protected inventory/catalog/audit routes (`403`) |

Passwords are generated locally in private `actors.env` (never committed or shared in chat). Authentication proves identity only — every endpoint enforces live database RBAC permissions independently.

### 12.7 Accepted Persistent Synthetic Inventory Dataset & Fixture Reproducibility (M.3C.1 / M.3C.2)

- **Accepted fixture totals (Sivaram's local `makerspace_v2_integration`, dataset `makerspace-v2-local-integration`):**
  - `categories = 5` (`4` active: `3` roots + `1` child under `int-consumables`; `1` inactive empty root `int-archived-empty`)
  - `resources = 9` (`8` active, `1` inactive; `5` `consumable`, `2` `reusable_tool`, `2` `asset`)
  - `resource_assets = 6` (`5` `available`, `1` `retired`; `4` `bookable`, `2` `nonbookable`; `0` needs attention; `4` with synthetic non-sensitive internal `notes`)
  - `inventory_movements = 17` (`stock_receipt=11`, `consumable_adjustment=2`, `admin_correction=1`, `loss_write_off=2`, `retirement_disposal=1`; unique keys, max len `86 <= 100`)
  - `idempotency_records = 18` (`5` `stock_receipt`, `4` `stock_adjustment`, `2` `physical_count`, `6` `asset_register`, `1` `asset_retire`; all `expires_at IS NULL`)
  - **Inventory business audit events = `34`** (all `int-admin`). Authentication/session row counts (`users`, `user_sessions`, auth `audit_logs`) vary with test logins/logouts and are **not** fixed fixture invariants.
- **Summary metrics verified via API:**
  - Active-only dashboard (`/reports/dashboard`): `8` active resources, `4` healthy (`in_stock`), `2` `low_stock`, `2` `out_of_stock`, `total_on_hand_qty = total_available_qty = "21.000"`.
  - All-resource classifications: `5` `in_stock`, `2` `low_stock`, `2` `out_of_stock`.
  - Inclusive replenishment (`/reports/low-stock`): `4` active resources (`INT-TOOL-HEX-001`, `INT-CON-GLV-003`, `INT-EQP-LSR-002`, `INT-CON-SLD-002`).
  - Student catalog browse (`/catalog/*`): `8` active resources, `4` active categories.

| SKU | Type / Mode | Active | `on_hand` / `available` | Threshold | Classification | `rev` | Moves / Durable |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `INT-CON-PLA-001` | `consumable` / `take_away` | `true` | `10.125` | `3.000` | `in_stock` | `"3"` | `3` / `4` |
| `INT-CON-SLD-002` | `consumable` / `take_away` | `true` | `3.500` | `5.000` | `low_stock` | `"1"` | `1` / `1` |
| `INT-CON-GLV-003` | `consumable` / `take_away` | `true` | `0.000` | `2.000` | `out_of_stock` | `"2"` | `2` / `2` |
| `INT-CON-TAPE-004` | `consumable` / `take_away` | `true` | `2.375` | `0.000` | `in_stock` | `"1"` | `1` / `1` |
| `INT-CON-RSN-005` | `consumable` / `take_away` | `false` | `3.000` | `2.000` | `in_stock` | `"3"` | `3` / `3` |
| `INT-TOOL-HEX-001` | `reusable_tool` / `take_away` | `true` | `0.000` | `1.000` | `out_of_stock` | `"0"` | `0` / `0` |
| `INT-TOOL-CAL-002` | `reusable_tool` / `both` | `true` | `2.000` | `1.000` | `in_stock` | `"2"` | `2` / `2` |
| `INT-EQP-CNC-001` | `asset` / `onsite_only` | `true` | `2.000` | `1.000` | `in_stock` | `"2"` | `2` / `2` |
| `INT-EQP-LSR-002` | `asset` / `onsite_only` | `true` | `1.000` | `1.000` | `low_stock` | `"3"` | `3` / `3` |

*(All `reserved_qty`, `allocated_qty`, and `unavailable_qty` counters remain `"0.000"`. Pooled positive-stock `reusable_tool` balance is intentionally absent because new non-consumable aggregate stock mutations are prohibited.)*

**Portable Fixture Package Status (Phase 4.8.3N.2A.3 — Independent Offline & Windows Live Acceptance Passed; macOS Unverified):**
- **Repository-owned portable package (`inventory-fixtures-v1`, HTTP-only, unchanged from independently accepted revision):**
  1. `infrastructure/fixtures/inventory_fixture_manifest_v1.json` contains the pinned approved business manifest (71,260 bytes, SHA-256 `95d1ae46723bd1e3e560c0bbe7035cec66579dcd8244ba0e3618d7cde59f8645`). The approved entities, operation order, deterministic keys and business outcomes are preserved.
  2. `backend/app/cli/inventory_fixtures.py` (Git LF blob `8bc08d2f41bd2be328225fefb78aa03e30a6fc4d`: `75,651` bytes, SHA-256 `5589b88b4a61a5a18959c4e3888876963c14ff13b12d88dbe827842b4a9074cc`; Windows CRLF working-tree checkout: `77,531` bytes, SHA-256 `5c347d14b22a6a624aa411c2d777b0d1b68a407f3f7295e59d9b789abe579744` — `1,880` CRLFs, identical LF content) supplies the source-supported `plan`, `run`, `recover`, and `verify` commands. Journal v2 verifies manifest-bound handles, alias provenance and original results. The local same-account dataset lock is independent of the journal filename. Use a single operator and exclude independent writers.
  3. `tests/backend/test_inventory_fixture_runner.py` (SHA-256 `a7cc2c4bfae4f110210765a948d11dc9a33a5be8975de797257cb0de524198e6`) passed independent offline reacceptance (N.2A.1B: `96` passed, `1` native Windows hardlink test skipped, `0` failed; independent probes `87/88` + `1` nonblocking P3 journal metadata observation).
  4. `infrastructure/fixtures/README.md` (SHA-256 `3d75c136fe03a09accd81157e2f08ba5cac995843f3613fbfbf6c7a23171d880`) documents the private directory, Windows ACL prerequisites, durability limits and CLI commands. macOS instructions are source-supported but **not yet runtime-verified**.

Fresh fixture creation is **no longer dependent on historical scratch scripts**. Seed synthetic auth before starting guarded serve, then use the source-supported `plan` / `run` / `verify` commands (`recover` only when an interrupted mutation requires it). **Do not reset or reseed existing persistent integration datasets.** The persistent `makerspace_v2_integration` environment (`127.0.0.1:5434` / `127.0.0.1:8000`) remains the intended frontend integration target; the separate temporary acceptance infrastructure created for N.2A.2B/C is **not** a frontend integration target. The runner checks the committed prefix before resuming, verifies completed runs before reporting success, and never redispatches earlier operations. W11 can recover an exact original result. Interrupted non-W10 work stays unresolved for manual reconciliation. Journal-backed verification requires all 18 W11 outcomes; without a journal the runner explicitly reports partial verification. Recovery and verification are business-state read-only. Authentication may write session and auth audit rows. The client cannot attest the physical database or prove database-internal ACLs or retention.

The manifest applies to the approved initial dataset lifetime. A replaced database requires a new approved dataset identity and cannot inherit prior handles. Keep PostgreSQL `127.0.0.1:5434` and HTTP `127.0.0.1:8000`; port `5435` is unsupported. Preserve the original persistent integration volume and exclude V1, main V2 and regression databases from any fresh fixture run.
- **Artifact distinctions:**
  1. *Accepted local persistent dataset:* Live rows inside Sivaram's local `makerspace_v2_integration` cluster (created in M.3C.2; not automatically shared). Remains the intended frontend acceptance target.
  2. *Portable fixture package:* The four repository files listed above (zero credentials, zero private execution journals, zero Windows-only runtime dependencies; unchanged from the N.2A.1B / N.2A.2C accepted revision).
  3. *Private execution journal:* Historical M.3C.2 audit artifact `m3c2_execution_journal.json` (`46,392` bytes, SHA-256 `29487aa65c36ffa2ed4a165218ee3fdb52359d7dd404d2659a8a728ffdb7b57f`) — stays strictly outside Git; **never commit or share**.
  4. *Verification & environment limits:* Both independent offline reacceptance (**N.2A.1B**) and actual Windows live execution acceptance against a separate isolated temporary PG 15.18 cluster (**N.2A.2C**: `34` executed, repeat `run` `0` executed / `34` skipped, `verify --verify-student` `full_journal_backed`, independent P3-2 student allowlist passed, exact restoration verified) have **passed**. Offline fault-injection evidence and live successful-run evidence remain distinct; not all recovery scenarios were exercised live. Native Windows hardlink testing was sandbox-skipped, and **macOS/POSIX execution has not yet been run**. HTTP-only clients cannot independently attest which physical PostgreSQL DB backs `127.0.0.1:8000` (start the backend via `app.cli.integration serve --target integration --port 8000`). On Windows, POSIX `0700`/`0600` mode bits do not replace NTFS ACLs.

---

## 13. Frontend Acceptance Checklist (14 Screens / Areas)

> **Status:** Saketh reported Inventory frontend commit **`b632a7ad060059dff1f48b0c7f5ac3368e7bf15e`** (`592` reported Vitest tests plus lint, typecheck, production build, Chromium and WebKit recovery checks — **not re-executed here**). **Live frontend integration remains disabled** until controlled commit, backend sync, and joint revision-specific acceptance.

| # | Screen / Area | Key Checks (Fixture & Live API) |
| --- | --- | --- |
| 1 | **Category Management** | Exact `slug` regex & trim; PATCH `description: null` clears while omitted fields preserve; `set_parent` `CATEGORY_CYCLE` (`422`); deactivate blocked by `CATEGORY_DEPENDENCY` (`409`); reactivate requires nonblank `reason` and active ancestors; pagination totals. |
| 2 | **Resource Catalog** | Uses 4 exact `limit=1` filter requests for metrics (no fake metrics route); exclusive `stock_status` / `low_stock_only` badges; combined filters & sort allowlist; pagination totals; `inventory_revision` kept as string. |
| 3 | **Resource Details** | Distinct `on_hand`/`reserved`/`allocated`/`unavailable`/`available` display; required non-null `sku`, `low_stock_threshold`, timestamps; inactive banner clarifying allowed vs blocked ops; linked assets & movements. |
| 4 | **Resource Forms (Create/Edit)** | Create defaults `low_stock_threshold` `"0"`, forbids explicit `null` (`422`); edit omits unchanged `low_stock_threshold` (never sends `null`); `description`/`location` allow `null` to clear; `UNIT_IMMUTABLE` (`409`) handling; `DUPLICATE_IDENTIFIER` (`409`) without expecting field metadata; integer-only threshold for non-consumables. |
| 5 | **Asset Directory** | Uses `limit=1` `.total` queries for Registered (incl. `retired`/`lost`), Available, Allocated, and Needs Attention (`maintenance` + `damaged`, excl. `lost`) with matching non-status filters; never filters only the loaded page; caches authorized resource/category lookups; avoids unsupported filters; no internal `notes`. |
| 6 | **Asset Details** | Uses `GET /assets/{id}` for `R`-only users and `GET /assets/{id}/admin` **only** when user holds `R+M`; handles `403 PERMISSION_DENIED`; displays retired units clearly. |
| 7 | **Asset Forms (Register/Edit/Retire)** | Register (`POST /resources/{id}/assets`) enforces `asset`/`reusable_tool`, active resource, condition in `new`/`good`/`fair`, bookability vs `usage_mode` & `max_booking_duration_minutes`, `Idempotency-Key`; edit omits `status` and blocks damaged/unusable while `available`; retire blocks committed/non-available (`LIFECYCLE_CONFLICT`) and sends `asset_id` as W11 target. |
| 8 | **Stock Receipt** | Active `consumable` resources **only** (new `asset`/`reusable_tool` aggregate receipts → `422 VALIDATION_ERROR`; serialized registration uses `POST /resources/{id}/assets`); positive exact decimal string (`<=3` dp, `<=99999999999.999`); nonblank `reason`; optional `expected_revision` string; paired `reference_type`/`reference_id`; single `Idempotency-Key`; blocked on inactive (`INACTIVE_RESOURCE`); double-submit replay `200 replayed: true`. |
| 9 | **Quantity Adjustment** | Active/inactive `consumable` resources **only** (new `asset`/`reusable_tool` aggregate adjustments → `422 VALIDATION_ERROR`): `consumable_adjustment` (active only), `admin_correction` (+/-, allowed inactive), `loss_write_off` (`<0`, allowed inactive); handles `INSUFFICIENT_STOCK`, `STALE_INVENTORY_REVISION`, `VALIDATION_ERROR` array + string shapes. |
| 10 | **Physical Count** | Calls **plural** `/physical-counts` on `consumable` resources **only** (new `asset`/`reusable_tool` counts → `422 VALIDATION_ERROR`); mandatory `expected_revision` string; handles `201` adjusted vs `200` zero-diff (`no_change: true`, `movement: null`) vs `200` replay; normalizes `-0` to `"0"`; stale revision refetch prompt. |
| 11 | **Movement History** | Displays all 13 movement types & 8 snapshots as exact strings; notes labels are current (not historical snapshots) and resolves `unit_of_measure` via cached resource lookup; inclusive tz-aware `from_time`/`to_time` preserving microsecond precision encoded with `URLSearchParams`; paired reference filters; joined `q` search; read-only; pagination totals. |
| 12 | **Student Inventory Experience** | Calls `/catalog/resources`, `/catalog/resources/{id}`, `/catalog/categories` (explicit `inventory.browse` grant); verifies **no** `sku`, `location`, threshold, breakdowns, notes, asset IDs, revision, or timestamps; `q` matches `name` only; shows booking-availability disclaimer. |
| 13 | **Operation Recovery (W11)** | Uses v2 namespace `makerspace.inventory.recovery.v2.env-<hexEnvironment>.api-<hexApi>.actor-<hexActor>.<operation>.target-<hexTarget>` (`NEXT_PUBLIC_RECOVERY_ENVIRONMENT_ID`, initial `makerspace-v2-local-integration`); preserves v1 untouched; stores **only** `{ actor_id, operation, target_type, target_id, idempotency_key }`; restores session (`/auth/me`), matches `actor_id`, and verifies `R+M` first; fails closed if storage or lookup fails; calls continuous `GET /api/v1/inventory/operations/{operation}/outcome?target_id=...` with single `Idempotency-Key`; distinguishes W11 target-mismatch `409` from mutation conflicts; `committed` displays original + separately refreshes current state; `unknown` and `legacy_reconciliation_required` remain unresolved with read-only links only — no auto-retry, replacement key, or implied manual replay authorization. |
| 14 | **Permission-Sensitive Navigation & Errors** | Gates menus with `inventory.browse` vs `inventory.read` vs `inventory.read && inventory.manage`; uses coordinated single-flight session recovery on `401` (preserving pending recovery handles, no blanket redirect loop); handles `403 CSRF_INVALID`, `403 ORIGIN_REJECTED`, `403 PERMISSION_DENIED`, and treats a rejection of a later attempt as NOT resolving an earlier uncertain attempt; live CORS check with `Idempotency-Key` header. |

---

## 14. Remaining Limitations & Joint Approval Checklist

### Remaining Limitations and Release Gates

1. **Completed targeted gates (historical context):** Targeted PostgreSQL revision acceptance (**Phase 4.8.3I** `4/4`), non-consumable aggregate policy & historical recovery (**4.8.3L-A**), lifecycle & attribution (**4.8.3L-B.1b** `11/11`), deterministic lock/concurrency (**4.8.3L-B.2b** `32/32` incl. `8` deadlock probes), dedicated privilege & authz (**4.8.3L-C** `7/7`), isolated integration environment (**M.3A–M.3B.3**), persistent fixture execution (**M.3C.2**: `34` original mutations, `6` replays, `9` W11 checks), and bounded corrections **N.1A/N.1B** (`310/310` offline, `15/15` new PG incl. `8` races, `13/13` adjacent PG, `6/6` gates) have passed.
2. **R01 / R02 reliability disposition open:** Native Windows FAISS DLL initialization crash (`0xc0000008` / `_swigfaiss`) and Windows `os.replace()` pointer replacement access-denied race on `current.json` remain open.
3. **Full backend regression pending:** Targeted suites passed separately (see §1 — do **not** sum overlapping totals); full repository backend regression remains pending.
4. **Live Ollama verification pending:** Not executed (`test_postgres_intelligence_qa.py` mocked Ollama).
5. **Pooled positive-stock `reusable_tool` provisioning deferred (Phase 5):** New aggregate stock receipts/adjustments/physical counts on `asset` and `reusable_tool` are prohibited (`422 VALIDATION_ERROR`); an authorized provisioning workflow for pooled reusable tools requires Phase 5 contract review. Aggregate stock policy remains unchanged.
6. **Workflow fixtures & downstream lifecycle integration not populated:** Damage, maintenance, booking, allocation, return, `reserved`/`allocated`/`maintenance`/`damaged`/`lost` asset statuses, `damaged`/`unusable` conditions, non-zero `reserved`/`allocated`/`unavailable` counters, and maintenance scheduling after retirement remain outside this fixture phase.
7. **No fabricated legacy reconciliation records & reverse-proxy `no-store` scope:** W11 `legacy_reconciliation_required` cannot be generated via W10 APIs and was not fabricated. `Cache-Control: no-store` is guaranteed on FastAPI application responses only (external proxies/gateways require separate config).
8. **OpenAPI snapshot & cosmetic edge cases:** Historical offline OpenAPI snapshot (`d7932a68...`, §1) is **not** the final committed revision-specific snapshot; expected `StarletteDeprecationWarning` on `TestClient` suites; raw `"-0.0"` on zero-diff `PhysicalCount` can log `"-0.000"` in audit (normalize client-side).
9. **Frontend status (reported by Saketh, not rerun here):** Reference commit `b632a7ad060059dff1f48b0c7f5ac3368e7bf15e` (`592` reported Vitest tests, lint, typecheck, production build, Chromium & WebKit recovery checks). **Actual Saketh frontend live acceptance remains pending**, and live frontend operations remain disabled.
10. **Portable fixture package accepted offline and on Windows live — macOS unverified:** The repository contains the sanitized portable package (`infrastructure/fixtures/inventory_fixture_manifest_v1.json`, `infrastructure/fixtures/README.md`, `backend/app/cli/inventory_fixtures.py`, `tests/backend/test_inventory_fixture_runner.py`; §12.7), unchanged from the accepted revision. Independent offline reacceptance (**N.2A.1B**: `9/9` `N2A1` findings closed, `96` passed / `1` native hardlink skipped, probes `87/88` + `1` P3 metadata note) and actual Windows live acceptance against a separate temporary PG 15.18 cluster (**N.2A.2C**: `34` executed, repeat `run` `0` executed / `34` skipped, `verify --verify-student` `full_journal_backed`, independent P3-2 student allowlist passed, exact original restoration verified) have passed. Fresh fixture creation no longer depends on historical scratch scripts; do **not** reset/reseed existing integration datasets. Four nonblocking P3 observations (`P3-1`–`P3-4`), native Windows hardlink testing, macOS/POSIX runtime verification, and temporary acceptance resource cleanup remain deferred/pending.
11. **Remaining Release Sequence (not started — API freeze NOT declared):**
    1. **N.1C** documentation closure *(completed)*.
    2. **N.2** portable fixture packaging *(completed)*.
    3. **N.2A** independent offline reacceptance (**N.2A.1B**), temporary environment preflight/provisioning (**N.2A.2A/B**), actual Windows live acceptance (**N.2A.2C**), and evidence closure (**N.2A.3**) *(completed; macOS/POSIX runtime execution unverified)*.
    4. Controlled temporary acceptance resource cleanup *(separate authorization required)*.
    5. Controlled backend commit.
    6. Matching committed revision-specific OpenAPI snapshot.
    7. Joint Inventory API freeze.
    8. Live Saketh frontend integration acceptance.
    9. Final reliability (`R01`/`R02`, full regression, live Ollama) and PR #5 acceptance/merge.
    *(This document does not declare API freeze, live frontend acceptance, or completion of the entire capstone.)*

### Compact Acceptance Traceability Matrix (`A01–A19` & Deferred `INV-018/019/021/022/023`)

**Authoritative references.** “Contract” means `phase-4-inventory-contract-v1.0-corrected.md` (review copy with ` (1)` suffix). Contract §13 (lines 710–843) supersedes conflicting earlier proposals. Apply its §13.7 extensions (lines 830–832) to A01, A06–A08, A10–A14 and A16. These cover manage-only denial, status/default/null parity, concurrent replay and reload recovery across all five durable operations, legacy protection, rollback and revision parity across movement callers, commitment preservation, hierarchy races, exact ledger boundaries and stable error details. Also apply `phase-4-inventory-ui-ux-specification.md` §§17–18 (lines 436–521) and `phase-4-inventory-source-verification-checklist.md` V01–V12 (lines 13–24). These are requirement references. The source-verification record supplies the historical execution results cited below.

| ID | Contract reference and requirement | Evidence and status | Remaining acceptance action |
| --- | --- | --- | --- |
| `A01` | §9, line 607. Sessions, independent permissions, Origin and CSRF, including manage-only mutation/replay denial under §13.7. | Historical backend policy coverage in `tests/integration/test_postgres_phase_4_3_1_policies.py:97` and 4.8.3D precedence tests. | Verify live anonymous, reader, manage-only and manager cases with no business writes on denied requests. |
| `A02` | §9, line 608. Student projections allow only safe active resources/categories. Hidden-field search and admin reads stay restricted. | Historical projection and access checks in `tests/integration/test_postgres_phase_4_1_hardening.py:297`. | Verify live response allowlists, hidden-field searches and student DOM isolation. |
| `A03` | §9, line 609. Permission-aware navigation and direct links across desktop, mobile and multiple-role accounts. Resolve authorization before mounting restricted content. | Reported fixture-only frontend progress in §1. | Verify live navigation, direct access and absence of restricted reads before authorization. |
| `A04` | §9, line 610. Server-side filtering, search, stable sort and exact totals before pagination. Distinguish threshold and stock-classification boundaries. | Historical CRUD and W16 boundary coverage in `tests/integration/test_postgres_resource_apis.py:89` and `tests/integration/test_postgres_phase_4_3_1_policies.py:367`. | Confirm live grid/table state, stable paging and server totals. |
| `A05` | §9, line 611. Create resources with zero balances. Validate identifiers, type and category, and preserve PATCH null/omission semantics. | Historical CRUD, validation and threshold coverage in `tests/integration/test_postgres_resource_apis.py:89`. | Verify defaults, forbidden fields and null/omitted behavior in live forms. |
| `A06` | §9, line 612. Direct asset UUID detail includes retired assets and preserves notes restrictions, status literals and nullable fields. | Historical asset and directory coverage in `tests/integration/test_postgres_asset_apis.py:106` and `tests/integration/test_postgres_phase_4_3.py:330`. | Verify live reader/admin projections, filtering, retired visibility, seven statuses and nullable records under §13.7. |
| `A07` | §9, line 613. Register exactly one asset and receipt atomically. Reject duplicate identifiers, invalid parents and denied PATCH fields. Preserve defaults and null rules. | Historical asset tests include deterministic tag and serial races in `tests/integration/test_postgres_asset_apis.py:106, 543`. | Verify live form behavior and rejected requests without partial effects. |
| `A08` | §9, line 614. Recover the original result or supported reconciliation for duplicate operations. Preserve canonical mismatch handling and a single business effect. §13.7 extends coverage to all five durable operations. | Historical W10/W11 evidence in `tests/integration/test_postgres_phase_4_2.py:598, 1311`, including retries, outcomes and legacy protection. | Finish live timeout-after-commit, reload-before-response, revoked permissions and duplicate-effect checks across all five. Keep unknown unresolved and preserve the original key. |
| `A09` | §9, line 615. Damaged/unusable assets cannot be booked or allocated. Restoration uses authorized workflows. Retirement respects active dependencies and is terminal. | Historical asset and shared-workflow execution in `tests/integration/test_postgres_asset_apis.py:106` and `phase-4-inventory-source-verification.md:619`. | Verify live stale-state booking/allocation rejection, authorized restoration, retirement blockers and a single successful retirement. |
| `A10` | §9, line 616. Receipt quantity precision, positive values, reference pairs, balance/ledger consistency and replay after concurrent stock changes. | Historical stock and exact numeric coverage in `tests/integration/test_postgres_stock_apis.py:102` and `tests/integration/test_postgres_phase_4_2.py:253`. | Confirm corrected revision handling on PostgreSQL and live exact-quantity input. Apply §13.7 shared-movement and rollback gates. |
| `A11` | §9, line 617. Signed adjustments and stock constraints. Reject stale physical counts without writes and replay committed results after a later movement. | Historical stale/count assertions in `tests/integration/test_postgres_phase_4_2.py:796` and 4.8.3D mocked revision HTTP evidence. | Verify the corrected parser with PostgreSQL and require a fresh physical observation and deliberate confirmation in the live stale flow. |
| `A12` | §9, line 618. Hide inactive resources from student discovery and disallow new requests, reservations, bookings, direct checkout, registration and ordinary stock intake. Preserve commitments and history and allow approved completion/correction. | Historical hardening and corrective checks in `tests/integration/test_postgres_phase_4_1_hardening.py:109` and `tests/integration/test_postgres_phase_4_3_1_policies.py:450`; non-consumable aggregate prohibition verified in 4.8.3L-A. | Verify live commitment preservation and completion without silent booking cancellation. Pooled positive-stock `reusable_tool` provisioning is deferred to Phase 5. |
| `A13` | §9, line 619. Category CRUD and root moves, cycle and race prevention, active dependencies, explicit reactivation and no cascade. | Historical category execution in `tests/integration/test_postgres_category_apis.py:343, 632`. Two pytest cases include 12 nested W14 scenarios. | Verify live tree behavior, root/null handling and dependency messaging. |
| `A14` | §9, line 620. Immutable ledger, paired references, global search, stable `created_at DESC, id ASC`, positive magnitudes and eight exact snapshots. Apply §13.6 inclusive timestamp rules and distinguish current labels. | Historical ledger and enrichment coverage in `tests/integration/test_postgres_movement_ledger_apis.py:87` and `tests/integration/test_postgres_phase_4_3.py:417`. Query source at `backend/app/api/inventory.py:868`. | Verify exact inclusive microsecond boundaries, offset equivalence, naive timestamp rejection, nulls, current-label privacy and immutability in live acceptance. |
| `A15` | §9, line 621. Exact metrics across more than 100 resources/assets, distinguish definitions from physical units, label retired inclusions, avoid cross-unit sums and preserve reports permissions. | Historical filtered totals and reporting in `tests/integration/test_postgres_phase_4_3_1_policies.py:367` and `tests/integration/test_postgres_reporting_apis.py:98`. | The required >100 live fixture and presentation assertions remain pending. Include a user without `reports.read`. |
| `A16` | §9, line 622. Session recovery via the shared provider, stable error shapes, protected content gating and no automatic mutation resubmit. | Historical W04/W11 focused results and 4.8.3D precedence results in §1. Recovery requirements in UI §17.2–17.3. | Verify live 401 recovery, stale-response discard after auth changes, error and network states, and no secret logging. A later rejected request leaves an earlier uncertain mutation unresolved. |
| `A17` | §9, line 623. Mounted CRUD and validation cases, duplicate clicks, pending/error/replay states, loading/empty/no-match, unknown routes and student isolation. | Saketh reported commit `b632a7ad060059dff1f48b0c7f5ac3368e7bf15e` (`592` Vitest tests, not rerun here). This review did not corroborate the full screen-by-screen assertion set. | Confirm mounted evidence against UI §18 and verify live screen states and isolation. |
| `A18` | §9, line 624. Live Safari/browser coverage across roles, mobile and keyboard navigation, logout/reload, outage recovery and duplicate prevention. | Reported fixture-only Chromium and WebKit runs in §1. | Verify live target browsers and roles, request counts and server-authoritative stock balances. |
| `A19` | §9, line 625. Repeat-safe admin permission sync adds missing canonical records and links for the approved existing role. Users, roles and unrelated grants are preserved. | Source at `backend/app/services/bootstrap.py:72` and a prepared integration test at `tests/integration/test_postgres_bootstrap_admin.py:135`. Current sync acceptance execution is not recorded in 4.8.2E or 4.8.3D. | Verify missing-only changes, an unchanged second run and expected admin `/me` permissions. |
| `INV-018` | §6.1, line 474. Optional exact direct/descendant category counts. | Deferred. Scoped list totals exist and have historical coverage in `tests/integration/test_postgres_category_apis.py:343`. | Omit optional counts or label exact scoped totals. Preserve the UI §15 deferral. |
| `INV-019` | §6.1, line 475. Readable movement reference labels. | Deferred. Type/UUID and paired filters have historical coverage in `tests/integration/test_postgres_movement_ledger_apis.py:87`. | Use type/ID fallback and only authorized destinations under UI §14.3. |
| `INV-021` | §6.1, line 477. Reuse exact Inventory totals and keep reports under `reports.read`. | Supported subset has historical W16 and reports coverage in `tests/integration/test_postgres_phase_4_3_1_policies.py:367` and `backend/app/api/reports.py:143`. | Complete A15 live metrics acceptance. A separate general metrics API remains deferred. |
| `INV-022` | §6.1, line 478. Deterministic asset directory sorting with configurable approved sorts. | Supported default asset-tag sort and ID tie-break in `backend/app/api/inventory.py:995, 1090`. Alternate and rejected sorts were covered historically in `tests/integration/test_postgres_phase_4_3.py:345`. | Verify that live sort controls expose only supported options. |
| `INV-023` | §6.1, line 479. Immutable movement facts and consistent units, with current labels explicitly distinguished from historical labels. | Historical ledger and unit-integrity coverage in `tests/integration/test_postgres_movement_ledger_apis.py:87` and `tests/integration/test_postgres_phase_4_1_hardening.py:465`. Historical label snapshots remain deferred. | Verify live current-label rendering, exact values and unchanged unit integrity under UI §14.3. |

**Execution scope.** See §1 for the categorized acceptance summary distinguishing offline unit tests (4.8.2E, 4.8.3D, M.3A.1), PostgreSQL integration runs (4.8.2E, 4.8.3I, 4.8.3L-A, 4.8.3L-B.1b, 4.8.3L-C), concurrency probes (4.8.3L-B.2b), M.3B.1–M.3B.3 integration infrastructure/auth/browser checks, and M.3C.2 persistent fixture checks (`34` original mutations, `6` replays, `9` W11 lookups). Do not sum overlapping runs into a single total. Frontend commit `b632a7ad060059dff1f48b0c7f5ac3368e7bf15e` checks were reported by Saketh and not rerun here. See `phase-4-inventory-source-verification.md` for full execution records.

### Joint Approval Checklist *(neither party has approved yet)*

This draft can be circulated for joint review while the gates above remain open. Live frontend acceptance uses the jointly approved and synchronized backend revision.

**Sivaram (Backend / Infrastructure):**
- [ ] Approve final endpoint paths, counts (28 inventory + 8 related), and permissions (`inventory.browse`, `inventory.read`, `inventory.manage`).
- [ ] Approve W04 14-code registry, W03/W13/W16/W18 schemas & classification/replenishment rules, W10 idempotency, and W11 outcome wire schema.
- [ ] Confirm retention wording (indefinite MVP `expires_at=None`) and `location` exclusion on student catalog projection.
- [ ] Confirm commit/push/sync plan for uncommitted working tree and PR #5 merge gate.
- [ ] Grant backend sign-off for API freeze and live integration.

**Saketh (Frontend / UI):**
- [ ] Confirm all 14 frontend screens/adapters align with exact field names, nullability, plural `/physical-counts`, decimal/revision strings, and 10-field student catalog.
- [ ] Confirm error handling supports both W04 shapes (`detail` string + validation array), missing/unknown codes, and no duplicate-identifier field metadata.
- [ ] Confirm W11 recovery handle persistence, actor partitioning, reload retention, separate current-state refresh, and zero automatic retries / replacement keys.
- [ ] Confirm legacy reconciliation UX stays strictly read-only (`/movements` + `/audit-logs`) with no override or repair actions.
- [ ] Grant frontend sign-off for API freeze and live integration.

---

# Part II — Preserved Earlier-Phase Platform API Reference (114 Total Endpoints)

> **CSRF & Origin Rule:** Every `POST`, `PATCH`, `PUT`, and `DELETE` endpoint **except** `POST /api/v1/auth/login` requires `X-CSRF-Token` (`require_csrf`). Whenever an `Origin` header is present on an Origin-protected request (`login`, `csrf`, or `require_csrf`), it must match `effective_allowed_origins`; missing `Origin` is permitted for compatible non-browser clients and never bypasses authentication, CSRF, or permissions.
> For **Inventory & Categories (28 endpoints)**, **see Part I, Section 2.1** (authoritative and standalone).

## II.1 Complete Non-Inventory Endpoint Summary (**86 endpoints**)

### Health (`backend/app/api/health.py` — 2)
| Method | Path | Auth / Permission | Response |
| --- | --- | --- | --- |
| `GET` | `/api/v1/health` | Public | `200 HealthResponse` |
| `GET` | `/api/v1/health/db` | Public | `200 DatabaseHealthResponse` |

### Auth (`backend/app/api/auth.py` — 4)
| Method | Path | Auth / Permission | CSRF | Request | Response |
| --- | --- | --- | --- | --- | --- |
| `POST` | `/api/v1/auth/login` | Public (rate-limited) | Origin check *(when present)* | `LoginRequest {email, password}` | `200 LoginResponse {user, csrf_token, idle_expires_at, absolute_expires_at}` + sets `HttpOnly` cookie |
| `POST` | `/api/v1/auth/logout` | Session | **Yes** | — | `200 LogoutResponse {detail}` + clears cookie |
| `GET` | `/api/v1/auth/me` | Session | No | — | `200 MeResponse {user, roles, permissions, idle_expires_at, absolute_expires_at}` |
| `GET` | `/api/v1/auth/csrf` | Session + Origin *(when present)* | No | — | `200 CsrfTokenResponse {csrf_token}` (stable session-bound token) |

### Users & RBAC (`users.py` 8 + `roles.py` 2 = 10)
| Method | Path | Permission | CSRF | Query / Request | Response |
| --- | --- | --- | --- | --- | --- |
| `GET` | `/api/v1/users/me` | Session | No | — | `200 UserProfileResponse` |
| `PATCH` | `/api/v1/users/me` | Session | **Yes** | `UpdateSelfProfileRequest {full_name?, department?}` | `200 UserProfileResponse` |
| `GET` | `/api/v1/users` | `users.read` | No | `limit`, `offset`, `is_active`, `role`, `q` | `200 UserListResponse` |
| `GET` | `/api/v1/users/{user_id}` | `users.read` | No | — | `200 AdminUserResponse` |
| `POST` | `/api/v1/users` | `users.create` | **Yes** | `CreateUserRequest {email, full_name, password, student_or_staff_id?, department?}` | `201 UserProfileResponse` |
| `PATCH` | `/api/v1/users/{user_id}/status` | `users.manage_status` | **Yes** | `UpdateUserStatusRequest {is_active, reason?}` | `200 UserStatusResponse {user, sessions_revoked}` |
| `POST` | `/api/v1/users/{user_id}/roles` | `roles.assign` | **Yes** | `AssignRoleRequest {role_id}` | `201 UserRoleAssignmentResponse` |
| `DELETE` | `/api/v1/users/{user_id}/roles/{role_id}` | `roles.assign` | **Yes** | — | `200 RoleRemovalResponse` |
| `GET` | `/api/v1/roles` | `roles.read` | No | — | `200 list[RoleResponse]` *(plain JSON array, not paginated)* |
| `GET` | `/api/v1/permissions` | `roles.read` | No | — | `200 list[PermissionResponse]` *(plain JSON array, not paginated)* |

### Projects (`projects.py` — 11)
| Method | Path | Auth / Permission | CSRF | Query / Request | Response |
| --- | --- | --- | --- | --- | --- |
| `POST` | `/api/v1/projects` | `projects.create` | **Yes** | `CreateProjectRequest {code, title, description?, objectives?, start_date?, target_end_date?}` | `201 ProjectResponse` *(always `proposed`)* |
| `GET` | `/api/v1/projects` | Session *(own/joined unless `projects.read_all`)* | No | `limit`, `offset`, `status`, `lead_id`, `q` | `200 ProjectListResponse` |
| `GET` | `/api/v1/projects/{project_id}` | Lead/member or `projects.read_all` | No | — | `200 ProjectDetailResponse` |
| `POST` | `/api/v1/projects/{project_id}/approve` | `projects.approve` *(no self-approval)* | **Yes** | `ApproveProjectRequest {notes?}` | `200 ProjectResponse` |
| `POST` | `/api/v1/projects/{project_id}/reject` | `projects.approve` *(no self-rejection)* | **Yes** | `RejectProjectRequest {reason?}` | `200 ProjectResponse` |
| `PATCH` | `/api/v1/projects/{project_id}/status` | `projects.manage` | **Yes** | `UpdateProjectStatusRequest {status: active\|on_hold\|completed\|cancelled, reason?}` | `200 ProjectResponse` |
| `POST` | `/api/v1/projects/{project_id}/lead` | Lead or `projects.manage` | **Yes** | `TransferLeadRequest {new_lead_id, reason?}` | `200 ProjectResponse` |
| `POST` | `/api/v1/projects/{project_id}/members` | Lead or `projects.manage` | **Yes** | `AddMemberRequest {user_id, role: supervisor\|member}` | `201 ProjectMemberResponse` |
| `DELETE` | `/api/v1/projects/{project_id}/members/{member_user_id}` | Lead or `projects.manage` | **Yes** | — | `200 ProjectMemberResponse` |
| `POST` | `/api/v1/projects/{project_id}/resources` | Active member/lead or `projects.manage` | **Yes** | `AddPlannedResourceRequest {resource_id, planned_qty, notes?}` | `201 ProjectResourceResponse` |
| `PATCH` | `/api/v1/projects/{project_id}/resources/{resource_id}` | Active member/lead or `projects.manage` | **Yes** | `UpdatePlannedResourceRequest {planned_qty?, notes?}` | `200 ProjectResourceResponse` |

### Requests (`requests.py` — 7)
| Method | Path | Auth / Permission | CSRF | Query / Request | Response |
| --- | --- | --- | --- | --- | --- |
| `POST` | `/api/v1/requests` | `requests.create` | **Yes** | `CreateRequestPayload {project_id?, purpose?, needed_from?, needed_until?, items: [{resource_id, requested_qty}]}` | `201 ResourceRequestDetailResponse` |
| `GET` | `/api/v1/requests` | Session *(own unless `requests.read_all`)* | No | `limit`, `offset`, `status`, `project_id` | `200 ResourceRequestListResponse` |
| `GET` | `/api/v1/requests/{request_id}` | Owner or `requests.read_all` | No | — | `200 ResourceRequestDetailResponse` |
| `POST` | `/api/v1/requests/{request_id}/cancel` | Owner or `requests.review` | **Yes** | `CancelRequestPayload {reason?}` | `200 ResourceRequestResponse` |
| `POST` | `/api/v1/requests/items/{item_id}/approve` | `requests.review` *(no self-review)* | **Yes** | `ApproveRequestItemPayload {approve_qty, reservation_expires_at?, comment?, idempotency_key?}` | `200 RequestReviewResponse` |
| `POST` | `/api/v1/requests/items/{item_id}/reject` | `requests.review` *(no self-review)* | **Yes** | `RejectRequestItemPayload {comment?}` | `200 RequestReviewResponse` |
| `POST` | `/api/v1/requests/expire-reservations` | `requests.review` | **Yes** | — | `200 ExpireReservationsResponse {expired_item_ids, expired_count}` |

### Allocations & Returns (`allocations.py` — 5)
| Method | Path | Auth / Permission | CSRF | Query / Request | Response |
| --- | --- | --- | --- | --- | --- |
| `POST` | `/api/v1/allocations/checkout` | `allocations.manage` | **Yes** | `CheckoutRequestItemPayload {request_item_id, allocated_qty, asset_id?, due_at?, notes?, idempotency_key?}` | `201 AllocationResponse` |
| `POST` | `/api/v1/allocations/direct` | `allocations.manage` | **Yes** | `DirectAllocationPayload {resource_id, allocated_to, allocated_qty, notes, asset_id?, project_id?, due_at?, idempotency_key?}` | `201 AllocationResponse` |
| `GET` | `/api/v1/allocations` | Session *(recipient unless `allocations.manage`)* | No | `limit`, `offset`, `status`, `resource_id` | `200 AllocationListResponse` |
| `GET` | `/api/v1/allocations/{allocation_id}` | Recipient or `allocations.manage` | No | — | `200 AllocationResponse` |
| `POST` | `/api/v1/allocations/{allocation_id}/returns` | `returns.record` | **Yes** | `RecordReturnPayload {returned_qty, return_condition, asset_id?, verified_unopened?, verified_at?, notes?, idempotency_key?}` | `201 ReturnResponse` |

### Bookings (`bookings.py` — 13)
| Method | Path | Auth / Permission | CSRF | Query / Request | Response |
| --- | --- | --- | --- | --- | --- |
| `GET` | `/api/v1/bookings/bookable-assets` | `bookings.create` | No | `limit`, `offset`, `resource_id` | `200 BookableAssetListResponse` |
| `GET` | `/api/v1/bookings/availability` | Session | No | `asset_id*`, `start_time*`, `end_time*` | `200 AssetAvailabilityResponse` |
| `POST` | `/api/v1/bookings` | `bookings.create` | **Yes** | `CreateBookingPayload {asset_id, start_time, end_time, project_id?, purpose?}` | `201 BookingResponse` |
| `GET` | `/api/v1/bookings` | Session *(own unless `bookings.read_all`)* | No | `limit`, `offset`, `status`, `asset_id` | `200 BookingListResponse` |
| `GET` | `/api/v1/bookings/{booking_id}` | Owner or `bookings.read_all` | No | — | `200 BookingDetailResponse` |
| `POST` | `/api/v1/bookings/{booking_id}/approve` | `bookings.manage` *(no self-approval)* | **Yes** | `ReviewBookingPayload {comment?}` | `200 BookingResponse` |
| `POST` | `/api/v1/bookings/{booking_id}/reject` | `bookings.manage` *(no self-rejection)* | **Yes** | `ReviewBookingPayload {comment?}` | `200 BookingResponse` |
| `POST` | `/api/v1/bookings/{booking_id}/check-in` | `bookings.manage` | **Yes** | — | `200 BookingResponse` |
| `POST` | `/api/v1/bookings/{booking_id}/check-out` | `bookings.manage` | **Yes** | — | `200 BookingResponse` |
| `POST` | `/api/v1/bookings/{booking_id}/cancel` | Owner or `bookings.manage` | **Yes** | `CancelBookingPayload {reason?}` | `200 BookingResponse` |
| `POST` | `/api/v1/bookings/{booking_id}/no-show` | `bookings.manage` | **Yes** | `ReviewBookingPayload {comment?}` | `200 BookingResponse` |
| `POST` | `/api/v1/bookings/{booking_id}/extensions` | Booking owner | **Yes** | `RequestExtensionPayload {requested_end_time}` | `201 BookingExtensionResponse` |
| `POST` | `/api/v1/bookings/extensions/{extension_id}/review` | `bookings.manage` *(no self-review)* | **Yes** | `ReviewExtensionPayload {approve, comment?}` | `200 BookingExtensionResponse` |

### Damage Reports (`damage.py` — 5)
| Method | Path | Auth / Permission | CSRF | Query / Request | Response |
| --- | --- | --- | --- | --- | --- |
| `POST` | `/api/v1/damage-reports` | `damage.report` | **Yes** | `CreateDamageReportPayload {resource_id, severity, description, quantity_affected?, asset_id?, allocation_id?, return_id?}` | `201 DamageReportResponse` |
| `GET` | `/api/v1/damage-reports` | Session *(own unless `damage.manage`)* | No | `limit`, `offset`, `status`, `resource_id` | `200 DamageReportListResponse` |
| `GET` | `/api/v1/damage-reports/{report_id}` | Reporter or `damage.manage` | No | — | `200 DamageReportResponse` |
| `PATCH` | `/api/v1/damage-reports/{report_id}/status` | `damage.manage` | **Yes** | `UpdateDamageStatusPayload {status: investigating\|repairing}` | `200 DamageReportResponse` |
| `POST` | `/api/v1/damage-reports/{report_id}/resolve` | `damage.manage` | **Yes** | `ResolveDamagePayload {status: resolved\|written_off, resolution_notes, restore_asset_if_clear?}` | `200 DamageReportResponse` |

### Maintenance (`maintenance.py` — 5)
| Method | Path | Permission | CSRF | Query / Request | Response |
| --- | --- | --- | --- | --- | --- |
| `POST` | `/api/v1/maintenance` | `maintenance.manage` | **Yes** | `ScheduleMaintenancePayload {resource_id, maintenance_type, description, scheduled_start?, scheduled_end?, asset_id?, damage_report_id?, quantity_affected?, assigned_to?}` | `201 MaintenanceRecordResponse` |
| `GET` | `/api/v1/maintenance` | `maintenance.manage` | No | `limit`, `offset`, `status`, `asset_id` | `200 MaintenanceListResponse` |
| `GET` | `/api/v1/maintenance/{maintenance_id}` | `maintenance.manage` | No | — | `200 MaintenanceRecordResponse` |
| `PATCH` | `/api/v1/maintenance/{maintenance_id}/status` | `maintenance.manage` | **Yes** | `UpdateMaintenanceStatusPayload {status: in_progress\|cancelled}` | `200 MaintenanceRecordResponse` |
| `POST` | `/api/v1/maintenance/{maintenance_id}/complete` | `maintenance.manage` | **Yes** | `CompleteMaintenancePayload {actual_start, actual_end, completion_notes, inspection_outcome, inspected_at, inspection_notes?}` | `200 MaintenanceRecordResponse` |

### Notifications (`notifications.py` — 4)
| Method | Path | Auth | CSRF | Query / Request | Response |
| --- | --- | --- | --- | --- | --- |
| `GET` | `/api/v1/notifications` | Session *(own)* | No | `limit`, `offset`, `is_read`, `notification_type` | `200 NotificationListResponse` |
| `GET` | `/api/v1/notifications/unread-count` | Session *(own)* | No | — | `200 UnreadCountResponse {unread_count}` |
| `POST` | `/api/v1/notifications/{notification_id}/read` | Owner | **Yes** | — | `200 NotificationResponse` |
| `POST` | `/api/v1/notifications/read-all` | Session *(own)* | **Yes** | — | `200 MarkAllReadResponse {marked_count}` |

### Audit Logs & Reports (`audit.py` 1 + `reports.py` 2 = 3 — Read-Only)
See Part I, Section 2.2 (rows 2, 3, 8) and Section 10 for exact semantics (including exclusive dashboard `low_stock_count` vs. inclusive `/reports/low-stock`).

### Documents, Vector Indexing & Grounded RAG Q&A (`documents.py` — 10)
| Method | Path | Permission | CSRF | Query / Request | Response |
| --- | --- | --- | --- | --- | --- |
| `POST` | `/api/v1/documents` | `documents.manage` | **Yes** | `multipart/form-data`: `title` (1–200), `category` (def `general`, <=50), `file` (PDF/DOCX/TXT, max `10 MiB`) | `201 DocumentUploadResponse {document, version}` |
| `POST` | `/api/v1/documents/{document_id}/versions` | `documents.manage` | **Yes** | `multipart/form-data`: `file` | `201 DocumentUploadResponse {document, version}` |
| `GET` | `/api/v1/documents` | `documents.read` | No | `limit` (1–100), `offset` (>=0), `category?`, `include_deleted` (`documents.manage`) | `200 DocumentListResponse` |
| `GET` | `/api/v1/documents/{document_id}` | `documents.read` | No | `include_deleted` (`documents.manage`) | `200 DocumentDetailResponse` |
| `GET` | `/api/v1/documents/{document_id}/versions/{version_number}` | `documents.read` | No | — | `200 DocumentVersionDetailResponse` |
| `DELETE` | `/api/v1/documents/{document_id}` | `documents.manage` | **Yes** | — | `200 DocumentDeleteResponse` |
| `GET` | `/api/v1/documents/index/status` | `documents.read` | No | — | `200 IndexStatusResponse` |
| `POST` | `/api/v1/documents/index/rebuild` | `documents.manage` | **Yes** | — | `200 IndexRebuildResponse` (`503` on Ollama error) |
| `POST` | `/api/v1/documents/search` | `documents.read` | **Yes** | `DocumentSearchRequest {query (1–2000), top_k (1–20, def 5), category?}` | `200 DocumentSearchResponse` (`503` on Ollama/index error) |
| `POST` | `/api/v1/documents/ask` | `documents.read` | **Yes** | `DocumentAskRequest {question (1–2000), top_k? (1–10), category?}` | `200 DocumentAskResponse` (`503` on Ollama/index error) |

*Grounded RAG abstention:* When insufficient evidence exists, returns `abstained: true`, `citations: []`, and `"answer": "I couldn't find enough information in the available documents to answer that."`.

### Operational Intelligence (`intelligence.py` — 6, all require `reports.read`)
Max date window: **366 days** (`422` if `end_date <= start_date` or `> 366` days). Numbers are computed deterministically by PostgreSQL, never generated by the LLM.

| Method | Path | CSRF | Query / Request | Response |
| --- | --- | --- | --- | --- |
| `GET` | `/api/v1/intelligence/most-used-resources` | No | `metric_basis` (`bookings`\|`allocations`), `start_date?`, `end_date?`, `limit` (1–50, def 10) | `200 MostUsedResourcesResponse` *(scheduled hours != physical runtime)* |
| `GET` | `/api/v1/intelligence/consumables/stock` | No | `low_stock_only` (def `false`), `limit` (1–100, def 20), `offset` (>=0) | `200 ConsumableStockResponse` *(**inclusive** replenishment: `avail <= threshold`)* |
| `GET` | `/api/v1/intelligence/consumables/depletion` | No | `start_date?`, `end_date?`, `limit` (1–50, def 10) | `200 ConsumableDepletionResponse` |
| `GET` | `/api/v1/intelligence/utilization` | No | `resource_type?`, `limit` (1–100, def 20), `offset` (>=0) | `200 ResourceUtilizationResponse` |
| `GET` | `/api/v1/intelligence/requests/summary` | No | `start_date?`, `end_date?` | `200 RequestSummaryResponse` |
| `POST` | `/api/v1/intelligence/ask` | **Yes** | `IntelligenceAskRequest {question (1–1000)}` | `200 IntelligenceAskResponse` (`503` on Ollama error; `status`: `answered`\|`unsupported`\|`clarification_needed`) |

### Unified AI Assistant (`assistant.py` — 1)
| Method | Path | Auth / Permission | CSRF | Request | Response |
| --- | --- | --- | --- | --- | --- |
| `POST` | `/api/v1/assistant/ask` | Session + route-specific RBAC (`documents.read` for RAG, `reports.read` for analytics; no fallback) | **Yes** | `AssistantAskRequest {question (1–1000), top_k? (1–10), category? (<=50)}` | `200 AssistantAskResponse` (`503` on Ollama/index error) |

Render `citations[]` clearly as **Documentation Sources** when `source === "documents_rag"`, and `data` + `metric_definition` + `date_range` as **Live Database Analytics** when `source === "operational_intelligence"`. Generic context-free questions return `status: "clarification_needed"`, `source: "none"`, `model: "deterministic_guard"` without calling Ollama.

---

## II.2 All 27 Canonical RBAC Permission Codes (`backend/app/core/permissions.py`)

- **Users & RBAC (5):** `users.read`, `users.create`, `users.manage_status`, `roles.read`, `roles.assign`
- **Projects (4):** `projects.create`, `projects.read_all`, `projects.approve`, `projects.manage`
- **Workflows & Inventory (8):** `requests.create`, `requests.read_all`, `requests.review`, `allocations.manage`, `returns.record`, `inventory.browse`, `inventory.read`, `inventory.manage`
- **Bookings, Damage & Maintenance (6):** `bookings.create`, `bookings.read_all`, `bookings.manage`, `damage.report`, `damage.manage`, `maintenance.manage`
- **Audit & Reports (2):** `audit.read`, `reports.read`
- **Documents & RAG (2):** `documents.read`, `documents.manage`

---

## II.3 Protocol Illustration: Minimal API Client & Session Pattern (TypeScript)

> **Protocol illustration only — NOT a replacement for the existing shared frontend API client and `AuthProvider`.** Frontend implementation must continue using the existing shared API client and `AuthProvider` so session coordination, CSRF state, multipart (`FormData`) handling, empty-response handling, and error parsing remain centralized.
> **Relative path rule:** Because `NEXT_PUBLIC_API_BASE_URL` already includes `/api/v1` (e.g., `http://localhost:8000/api/v1`), pass **relative paths** (e.g., `"/inventory/resources"`, **not** `"/api/v1/inventory/resources"`). Do **not** set `Content-Type: application/json` for `FormData` uploads (let the browser attach the multipart boundary).

```ts
// Protocol illustration only — use the existing shared API client and AuthProvider in frontend code.
let csrfToken: string | null = null;
export function setCsrfToken(token: string | null) { csrfToken = token; }

// Example: apiFetch<InventoryResourceListResponse>("/inventory/resources?is_active=true&limit=20")
export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const method = (init.method ?? "GET").toUpperCase();
  const headers = new Headers(init.headers);
  const isFormData = typeof FormData !== "undefined" && init.body instanceof FormData;
  if (init.body && !isFormData && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (["POST", "PATCH", "PUT", "DELETE"].includes(method) && csrfToken) {
    headers.set("X-CSRF-Token", csrfToken);
  }
  const res = await fetch(`${process.env.NEXT_PUBLIC_API_BASE_URL}${path}`, {
    ...init, method, headers, credentials: "include",
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({ detail: res.statusText }));
    throw Object.assign(new Error(typeof body.detail === "string" ? body.detail : "Validation failed"), {
      status: res.status, code: body.code, body,
    });
  }
  // Safe empty-response handling (e.g., 204 or zero-length body)
  const text = await res.text();
  return (text ? JSON.parse(text) : undefined) as T;
}
```

1. **Login:** `POST /api/v1/auth/login` (`apiFetch("/auth/login", ...)`) → save `data.csrf_token` in memory.
2. **Reload:** `GET /api/v1/auth/me` (`apiFetch("/auth/me")`) → if `200`, call `GET /api/v1/auth/csrf` (`apiFetch("/auth/csrf")`) and restore token in memory before checking any persisted W11 recovery handles.
3. **Logout:** `POST /api/v1/auth/logout` (`apiFetch("/auth/logout", { method: "POST" })`) with `X-CSRF-Token` → clear memory token and state.
4. **Coordinated `401` handling:** Run a single-flight session check via `/auth/me` instead of blindly redirecting on every `401`, preserving actor-partitioned recovery handles and pausing overlapping mutations while auth settles.
5. **Pagination & timestamps:** **Paginated list endpoints** return `{ items, total, limit, offset }`. Non-paginated list routes such as `GET /api/v1/roles` and `GET /api/v1/permissions` return plain JSON arrays (`backend/app/api/roles.py:16-51`). Encode ISO-8601 UTC query timestamps via `URLSearchParams`.
