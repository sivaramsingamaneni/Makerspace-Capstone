# Makerspace V2 — Frontend Integration Handoff (for Saketh)

**Repository:** `https://github.com/sivaramsingamaneni/Makerspace-Capstone.git`  
**Branch:** `develop`  
**Backend Baseline:** Commit `b9a8f67` + uncommitted Phases 9.1–9.8 (verified in Phase 9.9 read-only audit)  
**API Base Prefix:** `/api/v1`  
**Total Registered Endpoints:** **91 endpoints across 18 route prefixes**  
**Database Revision:** `c4d19f2e8a10` (27 PostgreSQL tables; tested against `makerspace_v2_test` / `makerspace_v2_test_runtime`)

> **Important:** All endpoint paths, query parameters, schemas, and permission codes below are derived directly from the registered FastAPI OpenAPI specification and Pydantic schemas. Do **not** assume unimplemented routes (such as password reset, role CRUD, or catalog CRUD).

---

## 1. Architecture Overview & Responsibilities

### Backend (Implemented — Phases 7–9.8)
- FastAPI + SQLAlchemy 2.x + PostgreSQL 15 (`psycopg` 3).
- Cookie-based opaque sessions (Argon2id password hashing, SHA-256 token hashes in PostgreSQL `user_sessions`).
- Synchronizer CSRF token (`X-CSRF-Token`) + strict `Origin` allowlist validation + explicit `CORSMiddleware`.
- Server-side RBAC backed live by PostgreSQL (**25 canonical dot-separated permission codes**).
- Row-level locking (`SELECT ... FOR UPDATE`), idempotency keys, append-only movement/audit/review/event ledgers, and PostgreSQL `btree_gist` booking overlap exclusion.
- Local-only AI backend (Ollama `nomic-embed-text` + `qwen2.5:3b` on `127.0.0.1:11434`, CPU `faiss-cpu` with immutable `current.json` pointer publication, strict Pydantic validation, and shared single-worker concurrency guard).

### Frontend (Saketh — Next.js 16 + TypeScript)
- **Next.js 16 + React + TypeScript** (default dev origins allowed by backend: `http://localhost:3000`, `http://127.0.0.1:3000`, `http://localhost:5173`, `http://127.0.0.1:5173`).
- Shared API client sending `credentials: "include"` and attaching `X-CSRF-Token` on all mutations (`POST`, `PATCH`, `PUT`, `DELETE`).
- In-memory CSRF token storage + reload restoration via `GET /api/v1/auth/csrf`.
- Auth context populated by `GET /api/v1/auth/me` (roles + permissions arrays for UI gating).
- Feature pages for Auth, Profile, Users/RBAC (admin), Projects, Requests, Allocations/Returns, Inventory, Bookings & Availability, Damage Reports, Maintenance, Notifications, Audit Logs, Dashboard Reports, Documents/RAG Q&A, Operational Intelligence, and Unified AI Assistant.
- Consistent loading, empty, pagination, error banner (`401`/`403`/`404`/`409`/`422`/`429`/`503`), and form validation UX.

---

## 2. Complete API Endpoint Reference (91 Endpoints)

> **CSRF Rule:** Every `POST`, `PATCH`, and `DELETE` endpoint **except** `POST /api/v1/auth/login` requires `X-CSRF-Token` and an allowed `Origin` header (enforced by `require_csrf`).

### 2.1 Health (2)
| Method | Path | Auth / Permission | Response |
| --- | --- | --- | --- |
| `GET` | `/api/v1/health` | Public | `200 HealthResponse` |
| `GET` | `/api/v1/health/db` | Public | `200 DatabaseHealthResponse` |

### 2.2 Auth (4)
| Method | Path | Auth / Permission | CSRF | Request | Response |
| --- | --- | --- | --- | --- | --- |
| `POST` | `/api/v1/auth/login` | Public (rate-limited) | Origin check | `LoginRequest {email, password}` | `200 LoginResponse {user, csrf_token, idle_expires_at, absolute_expires_at}` + sets `HttpOnly` cookie |
| `POST` | `/api/v1/auth/logout` | Session | **Yes** | — | `200 LogoutResponse {detail}` + clears cookie |
| `GET` | `/api/v1/auth/me` | Session | No | — | `200 MeResponse {user, roles, permissions, idle_expires_at, absolute_expires_at}` |
| `GET` | `/api/v1/auth/csrf` | Session + Origin | No | — | `200 CsrfTokenResponse {csrf_token}` (stable session-bound token; reconciles the stored hash if needed) |

### 2.3 Users & RBAC (10)
| Method | Path | Permission | CSRF | Query / Request | Response |
| --- | --- | --- | --- | --- | --- |
| `GET` | `/api/v1/users/me` | Session | No | — | `200 UserProfileResponse` |
| `PATCH` | `/api/v1/users/me` | Session | **Yes** | `UpdateSelfProfileRequest {full_name?, department?}` *(strict allowlist)* | `200 UserProfileResponse` |
| `GET` | `/api/v1/users` | `users.read` | No | `limit`, `offset`, `is_active`, `role`, `q` | `200 UserListResponse` |
| `GET` | `/api/v1/users/{user_id}` | `users.read` | No | — | `200 AdminUserResponse` |
| `POST` | `/api/v1/users` | `users.create` | **Yes** | `CreateUserRequest {email, full_name, password, student_or_staff_id?, department?}` | `201 UserProfileResponse` |
| `PATCH` | `/api/v1/users/{user_id}/status` | `users.manage_status` | **Yes** | `UpdateUserStatusRequest {is_active, reason?}` | `200 UserStatusResponse {user, sessions_revoked}` |
| `POST` | `/api/v1/users/{user_id}/roles` | `roles.assign` | **Yes** | `AssignRoleRequest {role_id}` | `201 UserRoleAssignmentResponse` |
| `DELETE` | `/api/v1/users/{user_id}/roles/{role_id}` | `roles.assign` | **Yes** | — | `200 RoleRemovalResponse` |
| `GET` | `/api/v1/roles` | `roles.read` | No | — | `200 list[RoleResponse]` |
| `GET` | `/api/v1/permissions` | `roles.read` | No | — | `200 list[PermissionResponse]` |

### 2.4 Projects (11)
| Method | Path | Auth / Permission | CSRF | Query / Request | Response |
| --- | --- | --- | --- | --- | --- |
| `POST` | `/api/v1/projects` | `projects.create` | **Yes** | `CreateProjectRequest {code, title, description?, objectives?, start_date?, target_end_date?}` | `201 ProjectResponse` *(always `proposed`)* |
| `GET` | `/api/v1/projects` | Session *(own/joined unless `projects.read_all`)* | No | `limit`, `offset`, `status`, `lead_id`, `q` | `200 ProjectListResponse` |
| `GET` | `/api/v1/projects/{project_id}` | Lead/member or `projects.read_all` | No | — | `200 ProjectDetailResponse` |
| `POST` | `/api/v1/projects/{project_id}/approve` | `projects.approve` *(no self-approval)* | **Yes** | `ApproveProjectRequest {notes?}` | `200 ProjectResponse` |
| `POST` | `/api/v1/projects/{project_id}/reject` | `projects.approve` *(no self-rejection)* | **Yes** | `RejectProjectRequest {reason?}` | `200 ProjectResponse` *(status `cancelled`)* |
| `PATCH` | `/api/v1/projects/{project_id}/status` | `projects.manage` | **Yes** | `UpdateProjectStatusRequest {status: active\|on_hold\|completed\|cancelled, reason?}` | `200 ProjectResponse` |
| `POST` | `/api/v1/projects/{project_id}/lead` | Lead or `projects.manage` | **Yes** | `TransferLeadRequest {new_lead_id, reason?}` | `200 ProjectResponse` |
| `POST` | `/api/v1/projects/{project_id}/members` | Lead or `projects.manage` | **Yes** | `AddMemberRequest {user_id, role: supervisor\|member}` | `201 ProjectMemberResponse` |
| `DELETE` | `/api/v1/projects/{project_id}/members/{member_user_id}` | Lead or `projects.manage` | **Yes** | — | `200 ProjectMemberResponse` *(soft-removed)* |
| `POST` | `/api/v1/projects/{project_id}/resources` | Active member/lead or `projects.manage` | **Yes** | `AddPlannedResourceRequest {resource_id, planned_qty, notes?}` | `201 ProjectResourceResponse` |
| `PATCH` | `/api/v1/projects/{project_id}/resources/{resource_id}` | Active member/lead or `projects.manage` | **Yes** | `UpdatePlannedResourceRequest {planned_qty?, notes?}` | `200 ProjectResourceResponse` |

### 2.5 Requests (7)
| Method | Path | Auth / Permission | CSRF | Query / Request | Response |
| --- | --- | --- | --- | --- | --- |
| `POST` | `/api/v1/requests` | `requests.create` | **Yes** | `CreateRequestPayload {project_id?, purpose?, needed_from?, needed_until?, items: [{resource_id, requested_qty}]}` | `201 ResourceRequestDetailResponse` |
| `GET` | `/api/v1/requests` | Session *(own unless `requests.read_all`)* | No | `limit`, `offset`, `status`, `project_id` | `200 ResourceRequestListResponse` |
| `GET` | `/api/v1/requests/{request_id}` | Owner or `requests.read_all` | No | — | `200 ResourceRequestDetailResponse` |
| `POST` | `/api/v1/requests/{request_id}/cancel` | Owner or `requests.review` | **Yes** | `CancelRequestPayload {reason?}` | `200 ResourceRequestResponse` |
| `POST` | `/api/v1/requests/items/{item_id}/approve` | `requests.review` *(no self-review)* | **Yes** | `ApproveRequestItemPayload {approve_qty, reservation_expires_at?, comment?, idempotency_key?}` | `200 RequestReviewResponse` |
| `POST` | `/api/v1/requests/items/{item_id}/reject` | `requests.review` *(no self-review)* | **Yes** | `RejectRequestItemPayload {comment?}` | `200 RequestReviewResponse` |
| `POST` | `/api/v1/requests/expire-reservations` | `requests.review` | **Yes** | — | `200 ExpireReservationsResponse {expired_item_ids, expired_count}` |

### 2.6 Allocations & Returns (5)
| Method | Path | Auth / Permission | CSRF | Query / Request | Response |
| --- | --- | --- | --- | --- | --- |
| `POST` | `/api/v1/allocations/checkout` | `allocations.manage` | **Yes** | `CheckoutRequestItemPayload {request_item_id, allocated_qty, asset_id?, due_at?, notes?, idempotency_key?}` | `201 AllocationResponse` |
| `POST` | `/api/v1/allocations/direct` | `allocations.manage` | **Yes** | `DirectAllocationPayload {resource_id, allocated_to, allocated_qty, notes, asset_id?, project_id?, due_at?, idempotency_key?}` | `201 AllocationResponse` |
| `GET` | `/api/v1/allocations` | Session *(recipient unless `allocations.manage`)* | No | `limit`, `offset`, `status`, `resource_id` | `200 AllocationListResponse` |
| `GET` | `/api/v1/allocations/{allocation_id}` | Recipient or `allocations.manage` | No | — | `200 AllocationResponse` |
| `POST` | `/api/v1/allocations/{allocation_id}/returns` | `returns.record` | **Yes** | `RecordReturnPayload {returned_qty, return_condition, asset_id?, verified_unopened?, verified_at?, notes?, idempotency_key?}` | `201 ReturnResponse` |

### 2.7 Inventory & Categories (27)
| Method | Path | Permission | CSRF | Query / Request | Response |
| --- | --- | --- | --- | --- | --- |
| `GET` | `/api/v1/inventory/catalog/resources` | `inventory.browse` | No | `limit`, `offset`, `resource_type`, `category_id`, `in_stock_only`, `q` *(name only)* | `200 CatalogResourceListResponse` *(active only; omits `sku`, `location`, stock breakdowns, `low_stock_threshold`, timestamps)* |
| `GET` | `/api/v1/inventory/catalog/resources/{resource_id}` | `inventory.browse` | No | — | `200 CatalogResourceResponse` *(`404` if missing or inactive)* |
| `GET` | `/api/v1/inventory/catalog/categories` | `inventory.browse` | No | `limit`, `offset`, `parent_id`, `root_only`, `q` | `200 CatalogCategoryListResponse` *(active only; omits admin timestamps/`is_active`)* |
| `GET` | `/api/v1/inventory/resources` | `inventory.read` | No | `limit`, `offset`, `resource_type`, `usage_mode`, `requires_approval`, `is_active`, `category_id`, `low_stock_only`, `out_of_stock_only`, `stock_status` (`in_stock`\|`low_stock`\|`out_of_stock`), `location`, `min_available_qty`, `max_available_qty`, `q`, `sort_by` (`name`\|`sku`\|`created_at`\|`updated_at`\|`available_qty`\|`on_hand_qty`), `sort_order` (`asc`\|`desc`) | `200 InventoryResourceListResponse` *(includes `inventory_revision` string)* |
| `POST` | `/api/v1/inventory/resources` | `inventory.read` + `inventory.manage` | **Yes** | `CreateResourcePayload {category_id, sku, name, resource_type, usage_mode?, unit_of_measure?, description?, location?, low_stock_threshold?, requires_approval?}` | `201 InventoryResourceResponse` *(initial stock always 0)* |
| `GET` | `/api/v1/inventory/resources/{resource_id}` | `inventory.read` | No | — | `200 InventoryResourceResponse` |
| `PATCH` | `/api/v1/inventory/resources/{resource_id}` | `inventory.read` + `inventory.manage` | **Yes** | `UpdateResourcePayload {category_id?, sku?, name?, description?, unit_of_measure?, location?, low_stock_threshold?, requires_approval?}` *(no stock/type/mode edits)* | `200 InventoryResourceResponse` |
| `POST` | `/api/v1/inventory/resources/{resource_id}/deactivate` | `inventory.read` + `inventory.manage` | **Yes** | — | `200 InventoryResourceResponse` *(soft-deactivate; no asset/movement cascade)* |
| `POST` | `/api/v1/inventory/resources/{resource_id}/reactivate` | `inventory.read` + `inventory.manage` | **Yes** | `ReactivatePayload {reason}` | `200 InventoryResourceResponse` *(active category required; no cascade)* |
| `POST` | `/api/v1/inventory/resources/{resource_id}/receipts` | `inventory.read` + `inventory.manage` | **Yes** | `StockReceiptPayload {quantity, reason, expected_revision?, reference_type?, reference_id?, idempotency_key?}` | `201` (new) / `200` (exact replay) `StockOperationResponse {resource, movement, replayed}` *(blocked if inactive)* |
| `POST` | `/api/v1/inventory/resources/{resource_id}/adjustments` | `inventory.read` + `inventory.manage` | **Yes** | `StockAdjustmentPayload {movement_type: consumable_adjustment\|admin_correction\|loss_write_off, quantity_delta, reason, expected_revision?, reference_type?, reference_id?, idempotency_key?}` | `201` (new) / `200` (exact replay) `StockOperationResponse {resource, movement, replayed}` *(ordinary `consumable_adjustment` blocked if inactive)* |
| `POST` | `/api/v1/inventory/resources/{resource_id}/physical-counts` | `inventory.read` + `inventory.manage` | **Yes** | `PhysicalCountPayload {counted_quantity, expected_revision, reason, idempotency_key?}` *(revision mandatory)* | `201` (adjusted) / `200` (zero-diff or replay) `PhysicalCountResponse {resource, movement?, no_change, replayed}` |
| `GET` | `/api/v1/inventory/assets` | `inventory.read` | No | `limit`, `offset`, `resource_id`, `status`, `condition`, `category_id`, `is_bookable`, `usage_mode`, `q`, `sort_by` (`asset_tag`\|`created_at`\|`updated_at`\|`status`\|`condition`), `sort_order` | `200 InventoryAssetListResponse` *(includes `resource_name`/`resource_sku`; no `notes`)* |
| `GET` | `/api/v1/inventory/assets/{asset_id}` | `inventory.read` | No | — | `200 InventoryAssetResponse` *(includes retired; no `notes`)* |
| `GET` | `/api/v1/inventory/assets/{asset_id}/admin` | `inventory.read` + `inventory.manage` | No | — | `200 InventoryAssetAdminDetailResponse` *(includes internal `notes`)* |
| `GET` | `/api/v1/inventory/resources/{resource_id}/assets` | `inventory.read` | No | `limit`, `offset`, `status`, `is_bookable` | `200 InventoryAssetListResponse` |
| `POST` | `/api/v1/inventory/resources/{resource_id}/assets` | `inventory.read` + `inventory.manage` | **Yes** | `CreateAssetPayload {asset_tag, serial_number?, condition?: new\|good\|fair, is_bookable?, max_booking_duration_minutes?, location?, purchased_at?, notes?, reason?, idempotency_key?}` | `201` (new) / `200` (replay) `AssetOperationResponse {asset, resource, movement, replayed}` *(`stock_receipt`, qty 1)* |
| `PATCH` | `/api/v1/inventory/assets/{asset_id}` | `inventory.read` + `inventory.manage` | **Yes** | `UpdateAssetPayload {asset_tag?, serial_number?, condition?, is_bookable?, max_booking_duration_minutes?, location?, purchased_at?, notes?}` *(no status/resource/snapshot edits)* | `200 InventoryAssetResponse` |
| `POST` | `/api/v1/inventory/assets/{asset_id}/retire` | `inventory.read` + `inventory.manage` | **Yes** | `RetireAssetPayload {reason, idempotency_key?}` | `200 AssetOperationResponse {asset, resource, movement, replayed}` *(`retirement_disposal`, qty 1; requires `available` & no active alloc/booking/maint/damage)* |
| `GET` | `/api/v1/inventory/movements` | `inventory.read` | No | `limit` (1–100), `offset` (>=0), `resource_id?`, `asset_id?`, `movement_type?`, `actor_id?`, `from_time?` *(tz-aware)*, `to_time?` *(tz-aware)*, `reference_type?` + `reference_id?` *(paired; `from_time <= to_time`)*, `q?` *(name/sku/tag/reason)* | `200 InventoryMovementListResponse` *(enriched with `resource_name`/`sku`/`asset_tag`/`actor_name`; read-only; excludes `idempotency_key`)* |
| `GET` | `/api/v1/inventory/categories` | `inventory.read` | No | `limit`, `offset`, `is_active`, `parent_id`, `root_only`, `q` | `200 CategoryListResponse` |
| `GET` | `/api/v1/inventory/categories/{category_id}` | `inventory.read` | No | — | `200 CategoryResponse` |
| `POST` | `/api/v1/inventory/categories` | `inventory.read` + `inventory.manage` | **Yes** | `CreateCategoryPayload {name, slug, description?, parent_id?}` | `201 CategoryResponse` |
| `PATCH` | `/api/v1/inventory/categories/{category_id}` | `inventory.read` + `inventory.manage` | **Yes** | `UpdateCategoryPayload {name?, slug?, description?}` | `200 CategoryResponse` |
| `PATCH` | `/api/v1/inventory/categories/{category_id}/parent` | `inventory.read` + `inventory.manage` | **Yes** | `SetCategoryParentPayload {parent_id}` | `200 CategoryResponse` *(cycle-checked)* |
| `POST` | `/api/v1/inventory/categories/{category_id}/deactivate` | `inventory.read` + `inventory.manage` | **Yes** | — | `200 CategoryResponse` *(blocked `409` if active children/resources exist)* |
| `POST` | `/api/v1/inventory/categories/{category_id}/reactivate` | `inventory.read` + `inventory.manage` | **Yes** | `ReactivatePayload {reason}` | `200 CategoryResponse` *(active ancestors required; no cascade)* |

### 2.8 Bookings (13)
| Method | Path | Auth / Permission | CSRF | Query / Request | Response |
| --- | --- | --- | --- | --- | --- |
| `GET` | `/api/v1/bookings/bookable-assets` | `bookings.create` | No | `limit`, `offset`, `resource_id` | `200 BookableAssetListResponse` *(active bookable assets only; no internal notes)* |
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

### 2.9 Damage Reports (5)
| Method | Path | Auth / Permission | CSRF | Query / Request | Response |
| --- | --- | --- | --- | --- | --- |
| `POST` | `/api/v1/damage-reports` | `damage.report` | **Yes** | `CreateDamageReportPayload {resource_id, severity, description, quantity_affected?, asset_id?, allocation_id?, return_id?}` | `201 DamageReportResponse` |
| `GET` | `/api/v1/damage-reports` | Session *(own unless `damage.manage`)* | No | `limit`, `offset`, `status`, `resource_id` | `200 DamageReportListResponse` |
| `GET` | `/api/v1/damage-reports/{report_id}` | Reporter or `damage.manage` | No | — | `200 DamageReportResponse` |
| `PATCH` | `/api/v1/damage-reports/{report_id}/status` | `damage.manage` | **Yes** | `UpdateDamageStatusPayload {status: investigating\|repairing}` | `200 DamageReportResponse` |
| `POST` | `/api/v1/damage-reports/{report_id}/resolve` | `damage.manage` | **Yes** | `ResolveDamagePayload {status: resolved\|written_off, resolution_notes, restore_asset_if_clear?}` | `200 DamageReportResponse` |

### 2.10 Maintenance (5)
| Method | Path | Permission | CSRF | Query / Request | Response |
| --- | --- | --- | --- | --- | --- |
| `POST` | `/api/v1/maintenance` | `maintenance.manage` | **Yes** | `ScheduleMaintenancePayload {resource_id, maintenance_type, description, scheduled_start?, scheduled_end?, asset_id?, damage_report_id?, quantity_affected?, assigned_to?}` | `201 MaintenanceRecordResponse` |
| `GET` | `/api/v1/maintenance` | `maintenance.manage` | No | `limit`, `offset`, `status`, `asset_id` | `200 MaintenanceListResponse` |
| `GET` | `/api/v1/maintenance/{maintenance_id}` | `maintenance.manage` | No | — | `200 MaintenanceRecordResponse` |
| `PATCH` | `/api/v1/maintenance/{maintenance_id}/status` | `maintenance.manage` | **Yes** | `UpdateMaintenanceStatusPayload {status: in_progress\|cancelled}` | `200 MaintenanceRecordResponse` |
| `POST` | `/api/v1/maintenance/{maintenance_id}/complete` | `maintenance.manage` | **Yes** | `CompleteMaintenancePayload {actual_start, actual_end, completion_notes, inspection_outcome, inspected_at, inspection_notes?}` | `200 MaintenanceRecordResponse` |

### 2.11 Notifications (4)
| Method | Path | Auth | CSRF | Query / Request | Response |
| --- | --- | --- | --- | --- | --- |
| `GET` | `/api/v1/notifications` | Session *(strictly own)* | No | `limit`, `offset`, `is_read`, `notification_type` | `200 NotificationListResponse` |
| `GET` | `/api/v1/notifications/unread-count` | Session *(strictly own)* | No | — | `200 UnreadCountResponse {unread_count}` |
| `POST` | `/api/v1/notifications/{notification_id}/read` | Owner | **Yes** | — | `200 NotificationResponse` |
| `POST` | `/api/v1/notifications/read-all` | Session *(strictly own)* | **Yes** | — | `200 MarkAllReadResponse {marked_count}` |

### 2.12 Audit Logs & Reports (3 — Read-Only)
| Method | Path | Permission | Query | Response |
| --- | --- | --- | --- | --- |
| `GET` | `/api/v1/audit-logs` | `audit.read` | `limit`, `offset`, `actor_id`, `action`, `entity_type`, `entity_id`, `from_time`, `to_time` | `200 AuditLogListResponse` |
| `GET` | `/api/v1/reports/dashboard` | `reports.read` | `upcoming_hours` (1–720, default 48) | `200 DashboardSummaryResponse` |
| `GET` | `/api/v1/reports/low-stock` | `reports.read` | `limit`, `offset` | `200 LowStockListResponse` |

### 2.13 Documents, Vector Indexing & Grounded RAG Q&A (10 — Phases 9.1–9.3, 9.8)
| Method | Path | Permission | CSRF | Query / Request | Response |
| --- | --- | --- | --- | --- | --- |
| `POST` | `/api/v1/documents` | `documents.manage` | **Yes** | `multipart/form-data`: `title` (1–200), `category` (default `general`, <=50), `file` (PDF/DOCX/TXT, max `10 MiB`) | `201 DocumentUploadResponse {document, version}` |
| `POST` | `/api/v1/documents/{document_id}/versions` | `documents.manage` | **Yes** | `multipart/form-data`: `file` | `201 DocumentUploadResponse {document, version}` |
| `GET` | `/api/v1/documents` | `documents.read` | No | `limit` (1–100), `offset` (>=0), `category?`, `include_deleted` (requires `documents.manage`) | `200 DocumentListResponse {items, total, limit, offset}` |
| `GET` | `/api/v1/documents/{document_id}` | `documents.read` | No | `include_deleted` (requires `documents.manage`) | `200 DocumentDetailResponse` *(metadata + `versions[]`; never exposes storage paths)* |
| `GET` | `/api/v1/documents/{document_id}/versions/{version_number}` | `documents.read` | No | — | `200 DocumentVersionDetailResponse` *(active docs only; `404` for deleted)* |
| `DELETE` | `/api/v1/documents/{document_id}` | `documents.manage` | **Yes** | — | `200 DocumentDeleteResponse {document, removed_files}` *(soft-delete + post-commit cleanup)* |
| `GET` | `/api/v1/documents/index/status` | `documents.read` | No | — | `200 IndexStatusResponse {ready, build_id?, model?, dimension?, chunk_count, built_at?, error?}` |
| `POST` | `/api/v1/documents/index/rebuild` | `documents.manage` | **Yes** | — | `200 IndexRebuildResponse {status, active_document_count, raw_chunk_count, indexed_chunk_count, deduplicated_chunks, skipped_documents}` *(Ollama error -> `503`)* |
| `POST` | `/api/v1/documents/search` | `documents.read` | **Yes** | `DocumentSearchRequest {query (1–2000), top_k (1–20, default 5), category?}` | `200 DocumentSearchResponse {query, total, results[]}` *(Ollama/index error -> `503`)* |
| `POST` | `/api/v1/documents/ask` | `documents.read` | **Yes** | `DocumentAskRequest {question (1–2000), top_k? (1–10), category?}` | `200 DocumentAskResponse` *(Ollama/index error -> `503`)* |

**Grounded RAG Q&A example (`POST /api/v1/documents/ask`):**
```json
// Request
{
  "question": "How long should the laser exhaust fan stay on after cutting acrylic?",
  "top_k": 4,
  "category": "safety"
}

// Response (200 — answered)
{
  "question": "How long should the laser exhaust fan stay on after cutting acrylic?",
  "answer": "Two minutes",
  "abstained": false,
  "citations": [
    {
      "source_ref_id": "S1",
      "document_id": "96b9f1ff-aa06-47f3-a635-1e7c89d4205c",
      "title": "CO2 Laser Cutter SOP",
      "version_number": 1,
      "source_filename": "laser_sop.txt",
      "page_number": 1,
      "section_title": "Exhaust Ventilation"
    }
  ],
  "model": "qwen2.5:3b",
  "retrieved_chunk_count": 4,
  "used_source_count": 4
}
```
When insufficient evidence exists (or the model abstains / cites no valid sources), the backend returns `abstained: true`, `citations: []`, and `"answer": "I couldn't find enough information in the available documents to answer that."`.

### 2.14 Operational Intelligence (6 — Phases 9.4–9.5.3)
All endpoints require **`reports.read`**. Every response includes `generated_at`, explicit `metric_definition`, and `date_range` (`{start_date, end_date, window_days}`) where windowed. Maximum date window is **366 days** (`422` if `end_date <= start_date` or `> 366` days).

| Method | Path | CSRF | Query / Request | Response |
| --- | --- | --- | --- | --- |
| `GET` | `/api/v1/intelligence/most-used-resources` | No | `metric_basis` (`bookings`\|`allocations`, default `bookings`), `start_date?`, `end_date?`, `limit` (1–50, default 10) | `200 MostUsedResourcesResponse` *(scheduled hours ≠ physical runtime)* |
| `GET` | `/api/v1/intelligence/consumables/stock` | No | `low_stock_only` (default `false`), `limit` (1–100, default 20), `offset` (>=0) | `200 ConsumableStockResponse` |
| `GET` | `/api/v1/intelligence/consumables/depletion` | No | `start_date?`, `end_date?`, `limit` (1–50, default 10) | `200 ConsumableDepletionResponse` *(from `consumable_issue` movements only)* |
| `GET` | `/api/v1/intelligence/utilization` | No | `resource_type?` (`asset`\|`reusable_tool`\|`consumable`), `limit` (1–100, default 20), `offset` (>=0) | `200 ResourceUtilizationResponse` |
| `GET` | `/api/v1/intelligence/requests/summary` | No | `start_date?`, `end_date?` | `200 RequestSummaryResponse` |
| `POST` | `/api/v1/intelligence/ask` | **Yes** | `IntelligenceAskRequest {question (1–1000)}` | `200 IntelligenceAskResponse` *(Ollama error -> `503`)* |

**Natural-language analytics example (`POST /api/v1/intelligence/ask`):**
```json
// Request
{ "question": "Which consumables are running low and need restocking?" }

// Response (200)
{
  "question": "Which consumables are running low and need restocking?",
  "status": "answered",
  "operation": "consumable_stock",
  "explanation": "1 consumable(s) are at or below their low-stock threshold: PLA Filament.",
  "data": {
    "generated_at": "2026-12-25T14:30:00Z",
    "metric_definition": "Point-in-time stock levels for active consumable resources...",
    "low_stock_only": true,
    "total": 1,
    "low_stock_total": 1,
    "limit": 20,
    "offset": 0,
    "items": [
      {
        "resource_id": "...",
        "sku": "PLA-001",
        "name": "PLA Filament",
        "unit_of_measure": "spool",
        "on_hand_qty": "4.000",
        "reserved_qty": "0.000",
        "allocated_qty": "0.000",
        "unavailable_qty": "0.000",
        "available_qty": "4.000",
        "low_stock_threshold": "5.000",
        "is_low_stock": true
      }
    ]
  },
  "metric_definition": "Point-in-time stock levels for active consumable resources...",
  "date_range": null,
  "generated_at": "2026-12-25T14:30:00Z",
  "limitations": [
    "Represents current point-in-time stock levels only, not historical depletion rate."
  ],
  "model": "qwen2.5:3b"
}
```
Possible `status` values: `"answered"`, `"unsupported"` (e.g. physical runtime hours, SQL, PII), `"clarification_needed"`. Numbers are computed deterministically by PostgreSQL — **never generated by the LLM**.

### 2.15 Unified AI Assistant (1 — Phases 9.6–9.6.2)
| Method | Path | Auth / Permission | CSRF | Request | Response |
| --- | --- | --- | --- | --- | --- |
| `POST` | `/api/v1/assistant/ask` | Session + **route-specific RBAC** (`documents.read` for RAG, `reports.read` for analytics; **no cross-route fallback**) | **Yes** | `AssistantAskRequest {question (1–1000), top_k? (1–10), category? (<=50)}` | `200 AssistantAskResponse` *(Ollama/index error -> `503`)* |

**Response shape (`AssistantAskResponse`):**
```json
{
  "question": "...",
  "source": "documents_rag",        // "documents_rag" | "operational_intelligence" | "none"
  "status": "answered",             // "answered" | "abstained" | "clarification_needed" | "unsupported"
  "answer": "...",
  "citations": [],                  // populated ONLY when source === "documents_rag"
  "operation": null,                // populated ONLY when source === "operational_intelligence"
  "data": null,                     // exact Phase 9.4 payload ONLY when source === "operational_intelligence"
  "metric_definition": null,
  "date_range": null,
  "limitations": ["..."],
  "generated_at": "2026-12-25T15:00:00Z",
  "model": "qwen2.5:3b"             // "deterministic_guard" when caught by pre-routing ambiguity guard
}
```
- **Knowledge vs. live analytics:** Render `citations[]` clearly as **Documentation Sources** when `source === "documents_rag"`, and render `data` + `metric_definition` + `date_range` clearly as **Live Database Analytics** when `source === "operational_intelligence"`.
- **Ambiguity guard:** Short, context-free requests (e.g. `"Show me the numbers."`) return `status: "clarification_needed"`, `source: "none"`, `model: "deterministic_guard"` without calling Ollama or requiring downstream permissions.
- **Permission isolation:** A user with only `documents.read` gets `403` if their question routes to `operational_intelligence` (and vice versa). The backend never falls back to the other route.

---

## 3. Authentication & CSRF Integration

The backend uses **HttpOnly opaque cookie sessions** (`ms_session` in dev, `__Host-ms_session` in prod) plus a **synchronizer CSRF token**. Never store session tokens or CSRF tokens in `localStorage`.

```ts
// Recommended minimal API client pattern
let csrfToken: string | null = null;

export function setCsrfToken(token: string | null) {
  csrfToken = token;
}

export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const method = (init.method ?? "GET").toUpperCase();
  const headers = new Headers(init.headers);
  if (init.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (["POST", "PATCH", "PUT", "DELETE"].includes(method) && csrfToken) {
    headers.set("X-CSRF-Token", csrfToken);
  }

  const res = await fetch(`${process.env.NEXT_PUBLIC_API_BASE_URL}${path}`, {
    ...init,
    method,
    headers,
    credentials: "include", // REQUIRED on every call
  });

  if (!res.ok) {
    const body = await res.json().catch(() => ({ detail: res.statusText }));
    throw Object.assign(new Error(body.detail ?? "Request failed"), {
      status: res.status,
      body,
    });
  }
  return res.json() as Promise<T>;
}
```

### Session Lifecycle Flow
1. **Login (`POST /api/v1/auth/login`):** Stores `HttpOnly` cookie automatically; save returned `csrf_token` in memory via `setCsrfToken(data.csrf_token)`.
2. **Page Reload / App Boot:**
   - Call `GET /api/v1/auth/me`. If `401`, show login page.
   - If `200`, immediately call `GET /api/v1/auth/csrf` and save the fresh rotated `csrf_token` in memory.
3. **Logout (`POST /api/v1/auth/logout`):** Sends `X-CSRF-Token`, clears server session and cookie; call `setCsrfToken(null)` and reset auth state.
4. **Session Expiry:** Idle timeout is **60 min** (sliding every 5 min); absolute max lifetime is **24 hr**. On any `401`, redirect to `/login`.

---

## 4. RBAC & All 25 Canonical Permission Codes

Always rely on the backend for enforcement. Use `me.permissions` from `GET /api/v1/auth/me` strictly for showing/hiding UI controls:

- **Users & RBAC (5):** `users.read`, `users.create`, `users.manage_status`, `roles.read`, `roles.assign`
- **Projects (4):** `projects.create`, `projects.read_all`, `projects.approve`, `projects.manage`
- **Requests, Allocations, Returns & Inventory (6):** `requests.create`, `requests.read_all`, `requests.review`, `allocations.manage`, `returns.record`, `inventory.read`
- **Bookings, Damage & Maintenance (6):** `bookings.create`, `bookings.read_all`, `bookings.manage`, `damage.report`, `damage.manage`, `maintenance.manage`
- **Audit & Reports (2):** `audit.read`, `reports.read` *(also gates `/api/v1/intelligence/*`)*
- **Documents & RAG (2):** `documents.read`, `documents.manage`

---

## 5. Pagination, Filtering, Timestamps & Error Handling

- **Pagination:** All list endpoints accept `limit` (`1–100`, default `20`) and `offset` (`>= 0`, default `0`) and return `{ items, total, limit, offset }`.
- **Timestamps:** Always send timezone-aware ISO-8601 UTC strings (e.g., `2026-12-23T10:00:00Z`). Always encode query parameters with `URLSearchParams` (raw `+00:00` in unencoded query strings becomes a space and returns `422`).
- **Status Codes:**
  - `401` — Unauthenticated, expired/revoked session, or deactivated user → clear state & redirect to login.
  - `403` — Missing permission, ownership denial, invalid/missing `X-CSRF-Token`, or disallowed `Origin`.
  - `404` — Resource not found.
  - `409` — Conflict (duplicate email/code/assignment, insufficient stock, overlapping booking/maintenance, invalid state transition, self-lockout, excessive return).
  - `422` — Validation error (invalid UUID, weak password, forbidden extra JSON field, non-integer non-consumable qty, invalid date range).
  - `429` — Too many failed login attempts (sliding window: 5 per 15 min per IP+email).
  - `503` — Local Ollama unavailable, missing model, timeout, queue busy (`OllamaBusyError`), or FAISS index uninitialized/corrupted (returned safely with static detail text on `/documents/index/rebuild`, `/documents/search`, `/documents/ask`, `/intelligence/ask`, and `/assistant/ask`). Core non-AI endpoints continue working normally.

---

## 6. Inventory Quantity Distinctions

Never display `on_hand_qty` as "available"! Always surface these distinctly:

| Field | Meaning |
| --- | --- |
| `on_hand_qty` | Total physical stock inside the Makerspace (includes reserved & unavailable). |
| `reserved_qty` | Pool-level units approved for requests but not yet checked out. |
| `allocated_qty` | Units currently checked out to users (physically outside). |
| `unavailable_qty` | Physical units damaged or under maintenance (not issuable). |
| `available_qty` | **Actually issuable quantity:** `on_hand_qty - reserved_qty - unavailable_qty`. |

*(Decimal quantities are serialized as strings/numbers with up to 3 decimal places; assets and reusable tools enforce integers.)*

---

## 7. Recommended Frontend Structure

```text
src/
  api/
    client.ts          # apiFetch(), CSRF holder, 401 handler
    auth.ts            # login, logout, me, refreshCsrf
    users.ts           # profile, admin users, roles, permissions
    projects.ts        # projects, approvals, lead, members, planned BOM
    requests.ts        # requests, approve/reject, cancel, expire
    allocations.ts     # checkout, direct, returns
    inventory.ts       # resources, movements
    bookings.ts        # bookings, availability, extensions
    damage.ts          # damage reports, status, resolve
    maintenance.ts     # schedule, status, complete
    notifications.ts   # list, unread-count, read, read-all
    audit.ts           # read-only audit log queries
    reports.ts         # dashboard, low-stock
  context/
    AuthContext.tsx    # user, roles, permissions, hasPermission()
  pages/               # grouped by domain above
```

---

## 8. Environment Variables & Local Development

- **Frontend env (Next.js 16):** `NEXT_PUBLIC_API_BASE_URL=http://localhost:8000/api/v1`. The value must include the `/api/v1` path prefix; frontend API wrapper paths are relative to this configured base and must not add `/api/v1` again. Endpoint tables and examples in this document show the full canonical `/api/v1/...` paths.
- **Cookie hostname alignment:** The frontend and backend API URLs must use the same hostname for cookie-based authentication. When the frontend is accessed through `http://localhost:3000`, use `http://localhost:8000/api/v1`. When the frontend is accessed through `http://127.0.0.1:3000`, use `http://127.0.0.1:8000/api/v1`. Do not mix `localhost` and `127.0.0.1`.
- **Backend env:** Copy `.env.example` → `.env` (never commit `.env`). Defaults allow `http://localhost:3000`, `http://127.0.0.1:3000`, `http://localhost:5173`, and `http://127.0.0.1:5173`.
- **Start backend locally (single-worker MVP, once target DB is migrated & seeded):**
  ```powershell
  uv run --project backend uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
  ```
- **Local AI prerequisites (optional — required only for RAG/AI endpoints):**
  - Run Ollama natively on `127.0.0.1:11434` with `nomic-embed-text` and `qwen2.5:3b` pulled manually.
  - Upload approved docs via `POST /api/v1/documents` and build the index via `POST /api/v1/documents/index/rebuild`.
- **Interactive OpenAPI docs (development only):** `http://127.0.0.1:8000/docs`

---

## 9. Integration Order & Common Pitfalls

### Recommended Integration Order
1. `api/client.ts` + `AuthContext` (`login`, `me`, `csrf`, `logout`)
2. Profile (`GET/PATCH /users/me`) + Notifications bell (`unread-count`, `read`, `read-all`)
3. Inventory listing (`GET /inventory/resources`) + Projects CRUD & approval
4. Requests → Approval → Allocations Checkout → Returns
5. Bookings + Availability calendar + Extensions + Damage/Maintenance
6. Admin Users/RBAC + Audit Logs + Dashboard & Low-Stock Reports

### Common Pitfalls
- Forgetting `credentials: "include"` → cookie never sent → constant `401`.
- Forgetting to call `GET /api/v1/auth/csrf` after page reload → `403 Missing CSRF token.` on first mutation.
- Sending raw ISO timestamps containing `+00:00` without `URLSearchParams` → `422`.
- Sending extra fields on `PATCH /api/v1/users/me` or other mutations → rejected with `422` (`extra="forbid"`).
- Using `idempotency_key` improperly — generate a fresh UUID per user action on checkout, direct allocation, return, and request-item approval to safely prevent double submits.

---

## 10. Known Backend Limitations & Integration Readiness

### Ready for Frontend Integration
- All **91 endpoints** across core workflows (Auth, Users/RBAC, Projects, Requests, Allocations/Returns, Inventory + Serialized Assets, Bookings + Bookable Assets, Damage, Maintenance, Notifications, Audit Logs, Reports), **Documents/RAG**, **Operational Intelligence**, and **Unified AI Assistant** are implemented and verified (`195` unit + `183` PostgreSQL integration tests).

### Known Limitations & Deployment Prerequisites
1. **Single-worker MVP architecture:** `login_rate_limiter` is in-memory and the shared `OllamaConcurrencyGuard` limits concurrent local Ollama inference to **`1`** (`wait_timeout_seconds=30.0`). Run Uvicorn with `--workers 1` for local/demo use.
2. **Local Ollama dependency:** `/documents/index/rebuild`, `/documents/search`, `/documents/ask`, `/intelligence/ask`, and `/assistant/ask` depend on local Ollama (`127.0.0.1:11434`). Expect cold-start latency (`~5–10s`) on first call after idle and `503` if Ollama is stopped or busy.
3. **Database rollout & runtime grants:** Apply Alembic migration `c4d19f2e8a10` explicitly (`-x target=test` or `-x target=main` — `env.py` fails closed without `-x target=...`) and grant `SELECT, INSERT, UPDATE` on `rag_documents` and `rag_document_versions` (plus narrow `DELETE` on `user_roles`) to non-owner runtime DB roles.
4. **Initial admin provisioning:** Run `uv run --project backend python -m app.cli.bootstrap_admin --email ... --full-name ...` interactively once against the target DB.
5. **Unsupported operational metrics:** Actual physical machine runtime/power-on hours and historical time-based occupancy are not recorded in the schema; `/intelligence/*` explicitly reports scheduled booking duration and point-in-time commitment ratios instead.
6. **Out-of-scope MVP APIs:** Self-service password change/reset, role/permission CRUD, and catalog/category CRUD are not exposed yet (seed catalog resources directly in PostgreSQL during dev).
7. **Uncommitted working tree:** Phases 9.1–9.8 remain uncommitted on `develop` pending release commit/push approval.
