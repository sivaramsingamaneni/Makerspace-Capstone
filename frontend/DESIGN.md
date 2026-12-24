# Makerspace Studio — Design System

**Project:** Makerspace V2 Frontend
**Branch:** `feature/frontend-skeleton`
**Status:** Visual prototype and production-oriented shell

This document is the source of truth for the light-mode visual language. The
current prototype keeps the approved inset workspace structure with the original
Makerspace Studio blue-grey palette.

## 1. Design identity

Makerspace Studio is a calm operational interface for lab managers,
technicians, students, and administrators managing physical resources, projects,
requests, allocations, and bookings.

It combines Apple-inspired refinement, Attio-inspired operational clarity, and
purposeful Bento composition. The interface should feel professional,
welcoming, and efficient rather than like a generic administration dashboard.

Avoid decorative marketing copy, neon colors, NeoBrutalism, heavy shadows,
repeated KPI tiles, arbitrary card decoration, and unnecessary charts.

## 2. Approved semantic color tokens

| Token | Hex | Purpose |
| --- | --- | --- |
| `--studio-canvas` | `#EDF1F6` | Cool mist application canvas |
| `--studio-surface` | `#FFFFFF` | Solid operational content surfaces |
| `--studio-navigation` | `#EDF1F6` | Navigation workspace environment |
| `--studio-foreground` | `#1B2939` | Primary text and headings |
| `--studio-accent` | `#345C85` | Actions, links, and active states |
| `--studio-muted` | `#64748B` | Muted text on solid white surfaces |
| `--studio-muted-strong` | `#526176` | Accessible secondary text on canvas/glass |
| `--studio-border` | `#DCE3EB` | Structural dividers and card borders |
| `--studio-control-border` | `#718096` | Interactive control boundaries |
| `--studio-selected` | `#E1EAF4` | Selected navigation background |
| `--studio-accent-hover` | `#2C4F76` | Hover and pressed accent state |
| `--studio-success` | `#2F6B4F` | Available and approved states |
| `--studio-warning` | `#855A2A` | Pending, reserved, and on-hold states |
| `--studio-danger` | `#934B4B` | Damage and destructive states |
| `--studio-neutral` | `#526176` | Neutral and completed states |

Components consume Tailwind semantic utilities mapped from these source
variables. Palette values must not be hardcoded in components.

### Contrast verification

Ratios below use WCAG 2 relative luminance calculations:

| Foreground | Background | Ratio | Use |
| --- | --- | ---: | --- |
| `#1B2939` | `#EDF1F6` | 13.01:1 | Primary canvas text |
| `#1B2939` | `#FFFFFF` | 14.76:1 | Primary surface text |
| `#345C85` | `#FFFFFF` | 6.96:1 | Accent text and controls |
| `#345C85` | `#EDF1F6` | 6.14:1 | Accent on canvas |
| `#526176` | `#EDF1F6` | 5.56:1 | Normal secondary canvas text |
| `#526176` | `#FFFFFF` | 6.31:1 | Normal secondary surface text |
| `#64748B` | `#FFFFFF` | 4.76:1 | Muted text on solid surfaces |
| `#718096` | `#FFFFFF` | 4.02:1 | Interactive boundaries |
| `#345C85` | `#E1EAF4` | 5.73:1 | Selected navigation text |
| `#FFFFFF` | `#345C85` | 6.96:1 | Accent button text |

`#64748B` is not used for normal text directly on the canvas or translucent
glass because its ratios there are below 4.5:1. Status colors are always paired
with text labels and never communicate meaning by color alone.

## 3. Frosted Glass

The approved material remains restrained CSS Frosted Glass:

- Background: `rgba(255, 255, 255, 0.30)`
- Backdrop blur: `10px`
- Surface opacity: `30%`

`.studio-glass` is used only for the sidebar, sticky header, and appropriate
navigation controls. Operational cards, tables, forms, and content remain solid
white surfaces.

Retain the opaque fallback, Safari and standard backdrop-filter declarations,
`prefers-reduced-transparency`, `[data-transparency="opaque"]`, and
reduced-motion support. Never use nested blur, element opacity, WebGL,
refraction, animated blur, or decorative gradients.

## 4. Typography and component styling

- Use the native system sans-serif stack from `globals.css`.
- Use `tabular-nums` for quantities, counts, IDs, dates, and metrics.
- Page title: 26px/32px semibold.
- Section title: 18px/24px semibold.
- Body and table text: 14px/20px.
- Metadata: 11–12px.
- Use 4px-based spacing and restrained 6px–12px radii.
- Prefer 1px structural borders and minimal elevation.
- Use Lucide icons with `strokeWidth={1.75}`.

## 5. Inset application workspace

The current shell is an inset application workspace:

- 220–240px persistent sidebar at `lg` and above.
- Accessible slide-over drawer below `lg`.
- 56px sticky frosted header.
- 8–12px workspace outer inset.
- 14–16px workspace corner radius.
- 24px page padding and 16px panel gaps.
- Solid white content surface inside the navigation environment.

The sidebar uses a compact Makerspace Studio wordmark, grouped navigation,
comfortable touch targets, and a subtle blue selected state. Unimplemented
navigation is visibly unavailable and must not create broken links.

## 6. Overview composition

The overview is an operational workspace:

1. Concise page heading.
2. Compact summary strip.
3. Resource availability with distinct inventory quantities.
4. Requests needing attention.
5. Compact project list.
6. Compact chronological booking list.

Cards vary because their information is different, not because of arbitrary
decoration. Inventory quantities preserve the backend distinction:

- `on_hand_qty`: total physical stock.
- `reserved_qty`: approved but not checked out.
- `allocated_qty`: checked out.
- `unavailable_qty`: damaged or under maintenance.
- `available_qty`: `on_hand_qty - reserved_qty - unavailable_qty`.

## 7. Prototype data states

The prototype supports two states using the same presentation components:

- **Empty:** unknown values use em dashes and concise connection messages.
- **Demo:** fictional, deterministic, clearly labelled records evaluate the
  populated layout.

Demo data lives in `src/components/prototype/prototype-data.ts`. It is typed,
isolated from API code, internally consistent, never persisted, and contains no
real personal information.

## 8. Responsive and accessibility requirements

| Width | Shell | Overview |
| --- | --- | --- |
| `>= 1024px` | Persistent sidebar | Two-column operational composition |
| `768px–1023px` | Drawer sidebar | Compact two-column/stacked layout |
| `< 768px` | Drawer sidebar | Single-column stack and 40px+ controls |

Require zero horizontal overflow, keyboard-accessible controls, visible focus,
drawer focus movement and restoration, Escape dismissal, dialog semantics,
accessible names, labelled statuses, reduced motion, and reduced transparency.
Unknown data is never represented as zero.

## 9. Module route conventions

Workspace modules reuse the shared inset shell, sidebar, sticky header, and
route-aware breadcrumb. Each module skeleton uses a concise page header with
the module context, title, description, and Lucide icon, followed by a solid
white status surface.

Skeleton routes explicitly state whether they are backend-supported but not yet
integrated, or planned without a documented backend route. They must not show
fabricated records, operational counts, fake users, permissions, or
non-functional action controls. An implemented module with no records will use
a separate data-backed empty state once API integration exists.

## 10. Engineering alignment

Use Next.js App Router, React, strict TypeScript, Tailwind CSS v4, and existing
Lucide dependencies. Prefer Server Components; use client code only for
prototype interaction. Do not add dependencies, authentication, API
communication, mutation, or production modules in this phase.

## 11. Anti-patterns

Do not introduce neon palettes, NeoBrutalism, thick black borders, hard offset
shadows, decorative gradients, repeated KPI grids, oversized empty cards,
generic explanatory copy, fake live data, excessive badges, nested Frosted
Glass, animated blur, or dark mode before its palette is approved.
