# Makerspace V2 — Frontend Integration Handoff (for Saketh)

**Repository:** `https://github.com/sivaramsingamaneni/Makerspace-Capstone.git`  
**Branch:** `develop`  
**Backend Baseline Commit:** `fc0c676` (`Complete Makerspace V2 backend APIs and release preparation`)  
**API Base Prefix:** `/api/v1`  
**Total Registered Endpoints:** **71 endpoints across 14 routers**  
**Database Revision:** `9a9a7e530518` (25 PostgreSQL tables; tested against `makerspace_v2_test` / `makerspace_v2_test_runtime`)

> **Important:** All endpoint paths, query parameters, schemas, and permission codes below are derived directly from the registered FastAPI OpenAPI specification at commit `fc0c676`. Do **not** assume unimplemented routes (such as password reset, role CRUD, or catalog CRUD).

---

## 1. Architecture Overview & Responsibilities

### Backend (Implemented — Commit `fc0c676`)
- FastAPI + SQLAlchemy 2.x + PostgreSQL 15 (`psycopg` 3).
- Cookie-based opaque sessions (Argon2id password hashing, SHA-256 token hashes in PostgreSQL `user_sessions`).
- Synchronizer CSRF token (`X-CSRF-Token`) + strict `Origin` allowlist validation + explicit `CORSMiddleware`.
- Server-side RBAC backed live by PostgreSQL (**23 canonical dot-separated permission codes**).
- Row-level locking (`SELECT ... FOR UPDATE`), idempotency keys, append-only movement/audit/review/event ledgers, and PostgreSQL `btree_gist` booking overlap exclusion.

### Frontend (Saketh — To Be Implemented)
- React/Vite (default dev origin allowed by backend: `http://localhost:5173` / `http://127.0.0.1:5173`).
- Shared API client sending `credentials: "include"` and attaching `X-CSRF-Token` on all mutations.
- In-memory CSRF token storage + reload restoration via `GET /api/v1/auth/csrf`.
- Auth context populated by `GET /api/v1/auth/me` (roles + permissions arrays for UI gating).
- Feature pages for Auth, Profile, Users/RBAC (admin), Projects, Requests, Allocations/Returns, Inventory, Bookings & Availability, Damage Reports, Maintenance, Notifications, Audit Logs, and Dashboard Reports.
- Consistent loading, empty, pagination, error banner (`401`/`403`/`404`/`409`/`422`/`429`), and form validation UX.

---

## 2. Complete API Endpoint Reference (71 Endpoints)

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
| `GET` | `/api/v1/auth/csrf` | Session + Origin | No | — | `200 CsrfTokenResponse {csrf_token}` (rotates hash in DB) |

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

### 2.7 Inventory (3 — Read-Only)
| Method | Path | Permission | Query | Response |
| --- | --- | --- | --- | --- |
| `GET` | `/api/v1/inventory/resources` | `inventory.read` | `limit`, `offset`, `resource_type`, `is_active` | `200 InventoryResourceListResponse` |
| `GET` | `/api/v1/inventory/resources/{resource_id}` | `inventory.read` | — | `200 InventoryResourceResponse` |
| `GET` | `/api/v1/inventory/movements` | `inventory.read` | `limit`, `offset`, `resource_id`, `movement_type` | `200 InventoryMovementListResponse` |

### 2.8 Bookings (12)
| Method | Path | Auth / Permission | CSRF | Query / Request | Response |
| --- | --- | --- | --- | --- | --- |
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

  const res = await fetch(`${import.meta.env.VITE_API_BASE_URL}${path}`, {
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

## 4. RBAC & All 23 Canonical Permission Codes

Always rely on the backend for enforcement. Use `me.permissions` from `GET /api/v1/auth/me` strictly for showing/hiding UI controls:

- **Users & RBAC (5):** `users.read`, `users.create`, `users.manage_status`, `roles.read`, `roles.assign`
- **Projects (4):** `projects.create`, `projects.read_all`, `projects.approve`, `projects.manage`
- **Requests, Allocations, Returns & Inventory (6):** `requests.create`, `requests.read_all`, `requests.review`, `allocations.manage`, `returns.record`, `inventory.read`
- **Bookings, Damage & Maintenance (6):** `bookings.create`, `bookings.read_all`, `bookings.manage`, `damage.report`, `damage.manage`, `maintenance.manage`
- **Audit & Reports (2):** `audit.read`, `reports.read`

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

- **Frontend env:** `VITE_API_BASE_URL=http://127.0.0.1:8000` (all API calls append `/api/v1/...`).
- **Backend env:** Copy `.env.example` → `.env` (never commit `.env`). Defaults allow `http://localhost:5173` and `http://127.0.0.1:5173`.
- **Start backend locally (once target DB is migrated & seeded):**
  ```powershell
  uv run --project backend uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
  ```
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

## 10. Known Backend Limitations & Deployment Prerequisites

1. **Main `makerspace_v2` DB rollout pending:** Migration `9a9a7e530518` (`user_sessions`) and the non-owner runtime role (with narrow `GRANT DELETE ON TABLE public.user_roles`) must be applied before pointing the backend at main `makerspace_v2`.
2. **Initial admin provisioning:** Run `uv run --project backend python -m app.cli.bootstrap_admin --email ... --full-name ...` interactively once against the target DB.
3. **Single-worker rate limiter:** `login_rate_limiter` is in-memory; swap to a shared store (Redis/PostgreSQL) before multi-worker production deployment.
4. **Out-of-scope MVP APIs:** Self-service password change/reset, role/permission CRUD, and catalog/category CRUD are not exposed yet (seed catalog resources directly in PostgreSQL during dev).
