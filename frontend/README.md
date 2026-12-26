# Makerspace V2 — Frontend

Web application for **Makerspace V2**, an integrated resource planning and operations management system for makerspaces. It provides the user interface for managing workflows such as inventory visibility, project planning, resource requests, allocations/returns, machine bookings, damage reports, maintenance, notifications, audit logs, and reporting.

## Technology Stack

- **Framework:** Next.js 16 (App Router)
- **UI Library:** React 19
- **Language:** TypeScript 5 (`strict` mode, `@/*` → `./src/*`)
- **Styling:** Tailwind CSS 4 (`@tailwindcss/postcss`) with Makerspace Studio semantic tokens
- **UI Utilities:** `lucide-react` (stroke width `1.75`) and `clsx`
- **Linting:** ESLint 9 (`eslint-config-next`)
- **Package Manager:** npm

## Design System

All visual, typography, color, frosted glass, accessibility, demo-state, and anti-pattern guidelines are documented in [`DESIGN.md`](./DESIGN.md) (**Makerspace Studio**). Read `DESIGN.md` before building or modifying UI components.

## Ownership

- **Primary Owner:** Developer 2 (Apple Silicon MacBook Air — Frontend and UI/UX)

## Prerequisites

- **Node.js** 22 LTS or newer (verified locally on Node.js `v25.8.2`)
- **npm** 10+ (verified locally on npm `11.11.1`)

## Setup & Installation

Install dependencies from the repository root or inside `frontend/`:

```bash
cd frontend
npm ci
```

## Local API Environment

Create `frontend/.env.local` for local development:

```dotenv
NEXT_PUBLIC_API_BASE_URL=http://localhost:8000/api/v1
```

`NEXT_PUBLIC_` variables are public and may be embedded in the browser bundle.
This value is only the backend API URL; never place database credentials,
session secrets, or other backend secrets in frontend environment files.

## Development Commands

Run these commands inside `frontend/`:

| Command | Description |
| --- | --- |
| `npm run dev` | Start the local development server at `http://localhost:3000` |
| `npm run lint` | Run ESLint checks |
| `npm run test` | Run the permanent API-layer test suite once |
| `npm run test:watch` | Run the API-layer tests in watch mode |
| `npm run typecheck` | Run TypeScript type checking (`tsc --noEmit`) |
| `npm run build` | Create an optimized production build |
| `npm run start` | Serve the production build locally |

API-layer tests live beside their implementations under
`src/lib/**/*.test.ts`. They use Vitest's native Fetch mocks and controlled
Node `window` globals. They do not contact FastAPI or PostgreSQL, access real
cookies, or use real credentials.

The tests do not verify real browser cookie, CORS, redirect, or multi-tab
behavior. Those boundaries require future browser end-to-end testing.
Authentication integration coordinates React state, redirects, session
restoration, overlapping operations, CSRF retrieval, and logout recovery.
CSRF retrieval is stable and session-bound: repeated retrieval across tabs
returns the same token rather than rotating or invalidating another tab's token.

## Folder Structure

```text
frontend/
├── .gitignore            # Ignores TypeScript incremental build cache (*.tsbuildinfo)
├── AGENTS.md             # Next.js 16 agent rules + Makerspace Studio DESIGN.md reference
├── DESIGN.md             # Makerspace Studio design system and a11y spec
├── eslint.config.mjs     # ESLint 9 flat configuration for Next.js & TypeScript
├── next.config.ts        # Next.js configuration
├── package.json          # Project metadata, scripts, and dependencies
├── package-lock.json     # Locked dependency tree for reproducible installs
├── postcss.config.mjs    # Tailwind CSS v4 PostCSS plugin configuration
├── tsconfig.json         # TypeScript compiler options and @/* path alias
└── src/
    ├── app/
    │   ├── (workspace)/
    │   │   ├── layout.tsx    # Reusable workspace route-group layout
    │   │   └── page.tsx      # Overview route at /
    │   │   ├── inventory/    # Inventory skeleton
    │   │   ├── requests/     # Requests skeleton
    │   │   ├── allocations/  # Allocations and returns skeleton
    │   │   ├── bookings/     # Bookings skeleton
    │   │   ├── projects/     # Projects skeleton
    │   │   ├── maintenance/  # Maintenance skeleton
    │   │   ├── damage-reports/
    │   │   ├── notifications/
    │   │   ├── admin/        # Users, roles, and audit log skeletons
    │   │   ├── reports/
    │   │   ├── knowledge/
    │   │   └── profile/
    │   ├── not-found.tsx     # Invalid-route experience
    │   ├── globals.css       # Tailwind CSS v4 entry and Studio tokens
    │   └── layout.tsx        # Root App Router layout and metadata
    ├── components/
    │   ├── layout/           # Workspace shell, navigation, and page skeletons
    │   └── prototype/        # Overview, demo data, component preview
    └── ...
```

## Current Status

The frontend foundation and Makerspace Studio tokens (`globals.css`, `.studio-glass` utility, root layout alignment, and Lucide icons) are initialized and verified. The visual prototype includes an inset application workspace, a reusable workspace route-group shell, empty/populated demo states, and component preview. Functional route skeletons now exist for the documented operational modules, with API integration and business workflows remaining pending.

### Workspace routes

| Route | Module | Status |
| --- | --- | --- |
| `/` | Overview | Approved prototype |
| `/inventory` | Inventory | Frontend skeleton; backend-supported |
| `/projects` | Projects | Frontend skeleton; backend-supported |
| `/requests` | Requests | Frontend skeleton; backend-supported |
| `/allocations` | Allocations & returns | Frontend skeleton; backend-supported |
| `/bookings` | Bookings | Frontend skeleton; backend-supported |
| `/maintenance` | Maintenance | Frontend skeleton; backend-supported |
| `/damage-reports` | Damage reports | Frontend skeleton; backend-supported |
| `/notifications` | Notifications | Frontend skeleton; backend-supported |
| `/admin/users` | User management | Frontend skeleton; backend-supported |
| `/admin/roles` | Role management | Frontend skeleton; backend-supported |
| `/admin/audit-logs` | Audit logs | Frontend skeleton; backend-supported |
| `/reports` | Reports and analytics | Frontend skeleton; backend-supported |
| `/profile` | User profile | Read-only authenticated profile |
| `/knowledge` | Knowledge assistant | Planned frontend integration; backend document and assistant APIs exist |

Authentication and permission boundaries are implemented for workspace routes,
including protected-route handling and permission-aware navigation. Live
operational module API calls and mutations remain pending integration.

### Pending Integration

- **Backend API client:** Implemented as a reusable client targeting the FastAPI backend under `/api/v1` (see [`docs/handoff/frontend-integration-handoff.md`](../docs/handoff/frontend-integration-handoff.md)).
- **Authentication, session restoration & logout recovery:** Implemented. The backend uses `HttpOnly` opaque session cookies (`credentials: "include"`), a stable session-bound synchronizer `X-CSRF-Token` header held in memory, and strict `Origin` validation.
- **Protected routes & permission-aware navigation:** Implemented using the authenticated session's backend-provided permissions.
- **Authenticated workspace identity & demo isolation:** Implemented. Workspace identity comes from the authenticated session, and fictional demo data is opt-in and clearly labelled.
- **Application-wide session recovery for future module API 401 responses:** Pending integration responsibility for each future operational module API integration.
- **CORS Alignment:** Backend `ALLOWED_ORIGINS` defaults to `http://localhost:3000`, `http://127.0.0.1:3000`, `http://localhost:5173`, and `http://127.0.0.1:5173`.
- **Live operational module API integrations:** Notifications, inventory, projects, requests, allocations/returns, bookings, damage reports, maintenance, admin users/RBAC, audit logs, dashboard reports, and Knowledge/assistant integrations remain pending. Auth views and the read-only authenticated profile are implemented.
