# Makerspace V2 — Frontend

Web application for **Makerspace V2**, an integrated resource planning and operations management system for makerspaces. It provides the user interface for managing workflows such as inventory visibility, project planning, resource requests, allocations/returns, machine bookings, damage reports, maintenance, notifications, audit logs, and reporting.

## Technology Stack

- **Framework:** Next.js 16 (App Router)
- **UI Library:** React 19
- **Language:** TypeScript 5 (`strict` mode, `@/*` → `./src/*`)
- **Styling:** Tailwind CSS 4 (`@tailwindcss/postcss`)
- **Linting:** ESLint 9 (`eslint-config-next`)
- **Package Manager:** npm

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

## Development Commands

Run these commands inside `frontend/`:

| Command | Description |
| --- | --- |
| `npm run dev` | Start the local development server at `http://localhost:3000` |
| `npm run lint` | Run ESLint checks |
| `npm run typecheck` | Run TypeScript type checking (`tsc --noEmit`) |
| `npm run build` | Create an optimized production build |
| `npm run start` | Serve the production build locally |

## Folder Structure

```text
frontend/
├── .gitignore            # Ignores TypeScript incremental build cache (*.tsbuildinfo)
├── AGENTS.md             # Auto-generated Next.js 16 developer/agent guidance
├── eslint.config.mjs     # ESLint 9 flat configuration for Next.js & TypeScript
├── next.config.ts        # Next.js configuration
├── package.json          # Project metadata, scripts, and dependencies
├── package-lock.json     # Locked dependency tree for reproducible installs
├── postcss.config.mjs    # Tailwind CSS v4 PostCSS plugin configuration
├── tsconfig.json         # TypeScript compiler options and @/* path alias
└── src/
    └── app/
        ├── globals.css   # Tailwind CSS v4 entry and base styles
        ├── layout.tsx    # Root App Router layout and metadata
        └── page.tsx      # Minimal starter home page
```

## Current Status

The frontend foundation is initialized and verified (`lint`, `typecheck`, and production `build` all pass). Only the minimal starter shell is currently implemented.

### Pending Integration

- **Backend API client:** Not yet implemented. All calls will target the FastAPI backend under `/api/v1` (see [`docs/handoff/frontend-integration-handoff.md`](../docs/handoff/frontend-integration-handoff.md)).
- **Authentication & CSRF:** Not yet implemented. The backend uses `HttpOnly` opaque session cookies (`credentials: "include"`), a synchronizer `X-CSRF-Token` header held in memory, and strict `Origin` validation.
- **CORS Alignment:** Backend `ALLOWED_ORIGINS` currently defaults to port `5173` (Vite). Before browser-based integration, update the backend environment configuration to allow `http://localhost:3000` and `http://127.0.0.1:3000` (or configure an appropriate proxy).
- **Feature Modules:** Auth views, profile, notifications, inventory, projects, requests, allocations/returns, bookings, damage reports, maintenance, admin users/RBAC, audit logs, and dashboard reports are pending.
