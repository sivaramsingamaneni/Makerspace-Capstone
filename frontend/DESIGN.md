# Makerspace Studio — Design System & UI Specification

**Project:** Makerspace V2 Frontend (`frontend/`)  
**Branch:** `feature/frontend-skeleton`  
**Status:** Design foundation implemented (`globals.css`, root layout, tokens); visual prototype and application shell not yet started

> **Reading Guide — Finalized vs. Proposed**
> - **[Finalized]** — Approved by the team. Do not change these values without explicit discussion and approval.
> - **[Proposed]** — Recommended implementation details derived from the finalized direction. Subject to refinement during visual testing and PR review.

---

## 1. Design Identity: Makerspace Studio

**[Finalized]** The visual identity for Makerspace V2 is **Makerspace Studio** — a calm, high-clarity operational interface tailored for lab managers, technicians, students, and administrators managing real physical inventory, projects, and equipment bookings.

It combines the strongest qualities of three influences without imitating any existing product:

| Influence | What We Adopt | What We Avoid |
| --- | --- | --- |
| **Apple** | Refined typographic hierarchy, generous breathing room, subtle depth, native system feel, restrained frosted surfaces | Heavy Liquid Glass effects, refraction shaders, decorative motion |
| **Attio** | Structured, high-density operational tables, crisp hairlines, calm contextual actions, filter-first workflows | Overly dense enterprise clutter or buried primary actions |
| **Bento** | Purposeful, asymmetric dashboard summaries sized by operational priority | Repetitive grids of identical KPI tiles or filler charts |

**Core principle:** Every surface, control, label, and spacing decision must serve a genuine user or operational workflow.

---

## 2. Color Palette & Semantic Tokens

### 2.1 Finalized Light Mode Palette & Supporting Accessibility Tokens

| Token Role | Name | Hex | Status | Primary Usage |
| --- | --- | --- | --- | --- |
| Canvas | Cool Mist | `#EDF1F6` | **[Finalized]** | Application background behind surfaces and chrome |
| Surface | Pure White | `#FFFFFF` | **[Finalized]** | Solid cards, tables, forms, inputs, charts, dialogs |
| Primary Text | Ink Slate | `#1B2939` | **[Finalized]** | Headings, body copy, table primary values, active labels |
| Primary Accent | Studio Blue | `#345C85` | **[Finalized]** | Primary buttons, active nav states, links, focus indicators |
| Muted Text | Slate Gray | `#64748B` | **[Finalized]** | Secondary labels, helper text, metadata on solid `#FFFFFF` surfaces |
| Border | Mist Border | `#DCE3EB` | **[Finalized]** | Subtle structural dividers, card outlines, table row separators |
| Strong Muted Text | Deep Slate | `#526176` | **[Finalized — A11y]** | Secondary text placed on `#EDF1F6` canvas or `.studio-glass` surfaces |
| Interactive Control Border | Control Slate | `#718096` | **[Finalized — A11y]** | Inputs, selects, checkboxes, and controls needing a visible boundary |

### 2.2 Semantic Color Token Mapping [Finalized]

Never hardcode hex values inside components. Keep **source variables (`--studio-*`)** separate from **Tailwind CSS v4 theme mappings (`--color-*`)** inside `src/app/globals.css` to avoid circular CSS variable references:

```css
/* Source tokens in frontend/src/app/globals.css */
:root {
  color-scheme: light;

  /* Finalized Makerspace Studio palette */
  --studio-canvas: #edf1f6;
  --studio-surface: #ffffff;
  --studio-foreground: #1b2939;
  --studio-accent: #345c85;
  --studio-accent-foreground: #ffffff;
  --studio-muted: #64748b;
  --studio-border: #dce3eb;

  /* Supporting accessibility tokens */
  --studio-muted-strong: #526176;
  --studio-control-border: #718096;

  /* Approved Frosted Glass material tokens */
  --studio-glass-bg: rgba(255, 255, 255, 0.3);
  --studio-glass-blur: 10px;
  --studio-glass-fallback-bg: #ffffff;
  --studio-glass-border: #dce3eb;

  /* Typography & radii */
  --studio-font-sans: ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont,
    "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  --studio-radius-sm: 0.375rem; /* 6px */
  --studio-radius-md: 0.5rem;   /* 8px */
  --studio-radius-lg: 0.75rem;  /* 12px */
}

/* Tailwind CSS v4 semantic theme mappings (non-circular) */
@theme inline {
  --color-canvas: var(--studio-canvas);
  --color-surface: var(--studio-surface);
  --color-foreground: var(--studio-foreground);
  --color-accent: var(--studio-accent);
  --color-accent-foreground: var(--studio-accent-foreground);
  --color-muted: var(--studio-muted);
  --color-muted-strong: var(--studio-muted-strong);
  --color-border: var(--studio-border);
  --color-control-border: var(--studio-control-border);

  --font-sans: var(--studio-font-sans);

  --radius-studio-sm: var(--studio-radius-sm);
  --radius-studio-md: var(--studio-radius-md);
  --radius-studio-lg: var(--studio-radius-lg);
}
```

### 2.3 Proposed Supporting Tokens Requiring Visual Testing [Proposed]

The following supporting roles are **proposals** to validate during UI implementation:

- **Studio Blue hover/active & soft tint:** Derive subtle hover/pressed states and low-contrast active backgrounds (e.g., for selected sidebar items) from `#345C85`.
- **Operational status hues (muted, accessible pairs):** Limit semantic statuses strictly to real Makerspace workflow states (always paired with text labels, never color alone):
  - *Positive / Available / Approved / Passed* → muted green/emerald
  - *Warning / Pending / Reserved / On Hold / Low Stock* → muted amber
  - *Critical / Damaged / Rejected / Overdue / Destructive* → muted rose/red
  - *Neutral / Draft / Cancelled / Completed* → slate/zinc derived from palette neutrals

### 2.4 Verified WCAG 2.1 Contrast Ratios (Light Palette)

WCAG 2.1 defines **large text** as at least **`24px` (`18pt`) for regular text** or approximately **`18.67px` (`14pt`) for bold text**. Computed directly against the finalized hex values (and `rgba(255, 255, 255, 0.30)` composited over `#EDF1F6` ≈ `#F2F5F9`):

| Foreground | Background | Ratio | WCAG AA | Usage Guidance |
| --- | --- | --- | --- | --- |
| `#1B2939` | `#FFFFFF` (Surface) | **14.76:1** | Pass (AAA) | Primary text on solid surfaces |
| `#1B2939` | `#EDF1F6` (Canvas) | **13.01:1** | Pass (AAA) | Headings/labels directly on canvas |
| `#1B2939` | Frosted over `#EDF1F6` | **13.50:1** | Pass (AAA) | Primary text over resting canvas |
| `#345C85` | `#FFFFFF` (Surface) | **6.96:1** | Pass | Links, active indicators, icons |
| `#345C85` | `#EDF1F6` (Canvas) | **6.14:1** | Pass | Active accents on canvas |
| `#345C85` | Frosted over `#EDF1F6` | **6.37:1** | Pass | Active nav item on glass over canvas |
| `#FFFFFF` | `#345C85` (Studio Blue) | **6.96:1** | Pass | Primary button label |
| `#526176` | `#FFFFFF` (Surface) | **6.31:1** | Pass | Strong muted text on white surfaces |
| `#526176` | `#EDF1F6` (Canvas) | **5.56:1** | Pass | Secondary text on canvas |
| `#526176` | Frosted over `#EDF1F6` | **5.77:1** | Pass | Secondary text on frosted glass over resting canvas |
| `#64748B` | `#FFFFFF` (Surface) | **4.76:1** | Pass | Appropriate for muted text on solid `#FFFFFF` surfaces |
| `#64748B` | `#EDF1F6` (Canvas) | **4.20:1** | **Fail (normal text)** | Large text only (`>= 24px` regular / `>= 18.67px` bold); use `#526176` for normal text |
| `#64748B` | Frosted over `#EDF1F6` | **4.35:1** | **Fail (normal text)** | Large text only; use `#526176` on frosted chrome |
| `#718096` | `#FFFFFF` / `#EDF1F6` / Glass | **4.02:1 / 3.54:1 / 3.67:1** | Pass (SC 1.4.11 `>= 3:1`) | Visible boundary for inputs, selects, checkboxes, interactive controls |
| `#DCE3EB` | `#FFFFFF` / `#EDF1F6` | **1.29:1 / 1.14:1** | Decorative only | Structural hairlines and table row dividers; never sole control boundary |

> **Important:** Use `text-muted` (`#64748B`) on solid `#FFFFFF` surfaces, `text-muted-strong` (`#526176`) on `#EDF1F6` canvas or frosted glass, `border-border` (`#DCE3EB`) for structural dividers, and `border-control-border` (`#718096`) where an interactive control requires a visible boundary.

### 2.5 Dark Mode Architectural Support

- **[Finalized]** Dark mode must be **architecturally supported** via CSS custom properties (semantic tokens rather than literal colors), so adding a dark theme later requires swapping token values only.
- **[Pending]** The exact dark mode palette (including its frosted glass opacity/tint) is **not yet finalized**. Do not invent or ship an unapproved dark palette as final.

---

## 3. Frosted Glass Material Specification

**[Finalized]** Makerspace Studio uses **standard CSS Frosted Glass** — not an Apple Liquid Glass recreation.

### 3.1 Approved Material Values [Finalized]

| Property | Approved Value |
| --- | --- |
| Surface opacity | `30%` (`0.30`) |
| Backdrop blur | `10px` |
| Light glass background | `rgba(255, 255, 255, 0.30)` |

Do **not** change these opacity or blur values without discussing the reason with the team first.

### 3.2 Allowed vs. Prohibited Surfaces [Finalized]

| Use Frosted Glass (`glass` surface) | Keep Solid (`#FFFFFF` surface) |
| --- | --- |
| Sidebar | Dashboard cards |
| Top navigation / header | Data tables |
| Floating toolbars (e.g., bulk action bars) | Forms and input fields |
| Selected dropdown menus | Charts |
| | Dialog / modal content |
| | Operational page bodies |

### 3.3 Explicit Prohibitions [Finalized]

- No refraction shaders, SVG displacement filters, or WebGL effects.
- No heavy animation libraries dedicated to glass/depth effects.
- **No nested blur effects** (never place a blurred dropdown, toolbar, or popover inside another blurred container that doubles GPU compositing cost — fall back to a solid `#FFFFFF` surface when layered over an active glass chrome surface).

### 3.4 CSS Implementation & Fallbacks [Finalized pattern]

Implemented in `frontend/src/app/globals.css`:

```css
.studio-glass {
  /* Opaque fallback for unsupported browsers or reduced-transparency mode */
  background-color: var(--studio-glass-fallback-bg);
  border-color: var(--studio-glass-border);
}

@supports (backdrop-filter: blur(10px)) or (-webkit-backdrop-filter: blur(10px)) {
  .studio-glass {
    background-color: var(--studio-glass-bg); /* rgba(255, 255, 255, 0.30) */
    -webkit-backdrop-filter: blur(var(--studio-glass-blur)); /* Safari support */
    backdrop-filter: blur(var(--studio-glass-blur));
  }
}

@media (prefers-reduced-transparency: reduce) {
  .studio-glass {
    background-color: var(--studio-glass-fallback-bg);
    -webkit-backdrop-filter: none;
    backdrop-filter: none;
  }
}

/* Explicit opaque override for future user accessibility settings */
.studio-glass-opaque,
[data-transparency="opaque"] .studio-glass {
  background-color: var(--studio-glass-fallback-bg);
  -webkit-backdrop-filter: none;
  backdrop-filter: none;
}
```

Never apply CSS `opacity` to the `.studio-glass` element itself so text, icons, and children remain fully opaque.

**Scroll-over-content caveat [Requires Visual Testing]:** Because `rgba(255, 255, 255, 0.30)` is highly translucent, scrolling dense table rows, dark `#1B2939` headings, or high-contrast badges directly beneath a sticky frosted top header or floating toolbar can temporarily reduce text readability. Test this explicitly in Safari and Chrome with real content scrolling underneath before finalizing dropdown/header layering.

---

## 4. Typography, Spacing, Radii & Elevation

### 4.1 Typography

- **[Finalized]** Use **native system sans-serif fonts** (no external Google Font network downloads; renders San Francisco natively on macOS/iOS, Segoe UI on Windows, Roboto on Android):
  ```css
  font-family: ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont,
    "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  ```
- **[Finalized]** Use **`tabular-nums`** (`font-variant-numeric: tabular-nums`) for all operational quantities, counts, stock balances, IDs, dates in columns, and dashboard metrics so columns align cleanly and numbers do not jitter during updates.
  - This is especially critical for the 5 distinct Makerspace inventory quantities: `on_hand_qty`, `reserved_qty`, `allocated_qty`, `unavailable_qty`, and `available_qty`.

**[Proposed] Type Scale:**

| Role | Size / Line Height | Weight | Tracking | Typical Use |
| --- | --- | --- | --- | --- |
| Page Title | `24px` / `32px` | `600` (Semibold) | `-0.02em` | Top-level view heading (`<h1>`) |
| Section Heading | `16px` / `24px` | `600` (Semibold) | `-0.01em` | Card title, detail section header |
| Body / Table Cell | `14px` / `20px` | `400` (Regular) | `normal` | Standard copy, forms, table values |
| Emphasized Body | `14px` / `20px` | `500` (Medium) | `normal` | Row titles, nav links, button labels |
| Table Header / Meta | `12px` / `16px` | `500` (Medium) | `0.02em`–`0.04em` | Column headers, helper labels, timestamps |
| Dashboard Metric | `28px`–`32px` / `36px` | `600` (Semibold) | `-0.02em` | Primary summary figures (`tabular-nums`) |

### 4.2 Spacing System [Finalized base / Proposed tokens]

- **[Finalized]** **4px-based spacing system** (standard Tailwind spacing scale: `1 = 4px`, `2 = 8px`, `3 = 12px`, `4 = 16px`, `6 = 24px`, `8 = 32px`).
- **[Proposed] Standard rhythm:**
  - Inline icon + label gap: `8px` (`gap-2`)
  - Form field label-to-input gap: `6px` (`gap-1.5`); between fields: `16px` (`gap-4`)
  - Card internal padding: `16px`–`24px` (`p-4` compact / `p-6` primary)
  - Grid / Bento cell gap: `16px` (`gap-4`) on mobile, `20px`–`24px` (`gap-5` / `gap-6`) on desktop
  - Main workspace padding: `16px` mobile (`px-4`), `24px` tablet (`sm:px-6`), `32px` desktop (`lg:px-8`)

### 4.3 Border Radii [Proposed]

Keep radii restrained and consistent (avoid pill-shaped cards or excessive rounding):

| Element | Radius | Tailwind |
| --- | --- | --- |
| Small controls, inputs, compact buttons, tooltips | `6px`–`8px` | `rounded-md` / `rounded-lg` |
| Nav items, badges (rectangular tags), dropdown items | `6px` | `rounded-md` |
| Cards, tables, Bento tiles, dropdown containers | `10px`–`12px` | `rounded-xl` (max standard) |
| Modals / dialogs | `12px` | `rounded-xl` |
| Status dots, user avatar circle | Full | `rounded-full` (only where circular makes sense) |

### 4.4 Depth, Borders & Shadows [Finalized principle / Proposed values]

- **[Finalized]** Prefer **subtle `1px` borders (`#DCE3EB`) and minimal shadows** over heavy elevation.
- **[Proposed]**
  - Solid cards & tables: `border border-border` with no shadow (or ultra-subtle `shadow-xs` if visual testing confirms needed).
  - Floating surfaces (dropdowns, popovers, dialogs, floating toolbars): `border border-border` + restrained neutral shadow (`0 4px 16px rgba(27, 41, 57, 0.08)`).

---

## 5. Layout Principles

### 5.1 Application Shell [Finalized structure / Proposed dimensions]

- Consistent authenticated workspace shell: **left sidebar** (frosted glass) + **sticky top header** (frosted glass) + **solid-card main workspace** over the `#EDF1F6` canvas.
- **[Proposed] Dimensions:**
  - Sidebar width: `240px` expanded on desktop (`>= 1024px`); slide-over drawer on tablet/mobile (`< 1024px`).
  - Top header height: `56px` (`h-14`).
  - Content max width: `1440px` centered inside the main area so ultra-wide screens stay readable and operational tables stay scannable.
- Navigation visibility is strictly **permission-driven** using the 23 canonical backend permission codes (never hardcoded role names).

### 5.2 Purposeful Bento Layouts (Dashboard Summaries) [Finalized]

- Use **asymmetric Bento grids** on dashboard/overview screens where cell size reflects real operational priority (for example: primary inventory health / low-stock action panel given more horizontal weight than secondary counts).
- Never create filler tiles just to complete a rectangle; every Bento tile must correspond to real data exposed by the backend (e.g., `GET /api/v1/reports/dashboard` and `GET /api/v1/reports/low-stock`).
- For users without `reports.read`, show a clean, compact personal workspace summary (own projects, requests, allocations, bookings, notifications) without fake metrics.

### 5.3 Structured Operational Modules (Attio-Inspired) [Finalized]

Operational routes (Inventory, Projects, Requests, Allocations, Bookings, Damage Reports, Maintenance, Users, Audit Logs) prioritize clarity and speed over decoration:

- **Consistent page header:** Page title, optional 1-line context, and right-aligned primary action (if permitted).
- **Compact toolbar:** Search/filters, status filters, and pagination aligned cleanly above or below solid-white data tables.
- **Scannable data tables:** Single-axis horizontal row borders (`#DCE3EB`), subtle row hover state, right-aligned numeric columns with `tabular-nums`, sticky/clear primary column where helpful, crisp status text badges.
- **Contextual actions:** Keep row actions minimal and permission-gated (avoid cluttered button rows; use a menu for secondary actions).
- **Honest inventory presentation:** Always distinguish `on_hand_qty`, `reserved_qty`, `allocated_qty`, `unavailable_qty`, and `available_qty`. Never label `on_hand_qty` as "available".
- **Detail views & forms:** Clean solid white sections, clear state transitions, explicit confirmation dialogs for irreversible or approval actions, and built-in guards hiding self-approval/self-review buttons.

### 5.4 Responsive Breakpoints [Proposed]

| Breakpoint | Range | Shell Behavior | Layout Strategy |
| --- | --- | --- | --- |
| Desktop | `>= 1024px` (`lg:`) | Persistent frosted sidebar + sticky header | Asymmetric Bento dashboard; full multi-column tables |
| Tablet | `768px–1023px` (`md:`) | Drawer sidebar to preserve horizontal room | 2-column Bento grid; scrollable tables |
| Mobile | `< 768px` | Drawer sidebar + compact header | Single-column stack; `overflow-x-auto` tables or compact stacked summaries; `40px–44px` minimum touch targets |

---

## 6. Anti-Patterns: Avoiding Generic AI-Generated Design

**[Finalized]** Explicitly avoid all of the following across every Makerspace Studio screen:

1. **Excessive gradients and decorative backgrounds** — no purple/blue mesh blobs, glowing orbs, or multi-stop gradient headers.
2. **Unnecessary cards and charts** — do not wrap every single line of text in its own bordered card or add charts that do not answer a real operational question.
3. **Repetitive grids of identical KPI cards** — avoid 4–8 cookie-cutter equal-sized stat boxes stacked mechanically.
4. **Excessive rounded corners** — do not use `rounded-3xl` / pill shapes on cards, tables, or containers.
5. **Random accent colors** — Studio Blue (`#345C85`) is the single brand accent; status hues are reserved solely for meaningful workflow states.
6. **Decorative badges and icons** — no arbitrary icon bubbles, sparkles, or "New / Live / Pro" pills without operational meaning.
7. **Excessive animations and hover effects** — no bouncing cards, heavy scale-on-hover transforms, shimmer backgrounds, or continuous pulsing dots. Stick to subtle `150ms` opacity/color/border transitions.
8. **Generic marketing copy inside operational pages** — no "Empower your makerspace workflow!" taglines, welcome banners, or fluffy helper text.
9. **Fake statistics, invented business data, or unsupported functionality** — never display mock metrics, placeholder charts disguised as real data, or UI controls for unimplemented backend APIs (e.g., password reset, role CRUD, or catalog CRUD).

---

## 7. Component Strategy (Hybrid Approach)

**[Finalized]** Use a balanced hybrid component strategy tailored to a two-person team:

1. **Custom Tailwind components** (`src/components/layout/`, `src/components/shared/`, `src/features/*/`):
   - Application shell (sidebar, top header, mobile drawer, floating toolbars).
   - Domain-specific operational interfaces (inventory 5-quantity displays, request/allocation forms, booking availability views, approval banners, Bento dashboard panels).
   - Standard layout wrappers (`PageHeader`, `EmptyState`, `ErrorBanner`, `PermissionGate`, `StatusBadge`, `Pagination`).
2. **Selective `shadcn/ui` components** (`src/components/ui/`):
   - Adopt **only** accessible interactive primitives where keyboard navigation, focus management, ARIA roles, and screen-reader behavior are non-trivial (e.g., Dialog/Modal, DropdownMenu, Popover, Select/Combobox, Tooltip, Tabs).
   - Restyle copied primitives to consume Makerspace Studio semantic tokens (solid `#FFFFFF` dialog bodies, approved frosted glass only on selected dropdown menus — never nested blur).
   - Do **not** install or copy unused shadcn/ui components speculatively.
3. **Icons — Lucide (`lucide-react`)** **[Finalized stroke / Proposed sizing]**:
   - Consistent stroke weight: **`1.75`** globally (`strokeWidth={1.75}`).
   - Consistent sizing: `16px` (`w-4 h-4`) inside buttons, table actions, badges, and metadata; `18px`–`20px` (`w-4.5 h-4.5` / `w-5 h-5`) in sidebar navigation and top header controls.
   - Purely decorative icons paired with text use `aria-hidden="true"`; icon-only buttons require explicit `aria-label`.
4. **Reuse discipline:** Build a feature component locally inside `src/features/<domain>/` first. Promote it to `src/components/shared/` or `src/components/ui/` only when a second real requirement justifies reuse.

---

## 8. Accessibility & Performance Requirements

### Accessibility [Finalized requirements]

- **WCAG AA contrast:** All normal text must meet `>= 4.5:1` and large text / essential UI boundaries `>= 3.0:1`. Verify `#64748B` placement carefully (see §2.4).
- **Keyboard navigation:** Every interactive action (nav links, filters, tables actions, forms, menus, dialogs) must be reachable and operable via keyboard (`Tab`, `Shift+Tab`, `Enter`, `Space`, Arrow keys, `Esc`).
- **Visible focus indicators:** Never remove focus outlines without replacing them. Use clear `focus-visible:ring-2` styling in Studio Blue (`#345C85`) with offset so focus is unmistakable on both solid and frosted surfaces.
- **Accessible dialogs & menus:** Focus moves into open dialogs, traps focus while open, closes on `Esc`, and returns focus to the triggering element on close. Menus use proper ARIA roles and keyboard traversal.
- **Reduced motion:** Respect `@media (prefers-reduced-motion: reduce)` by disabling non-essential transitions and drawer slides.
- **Reduced transparency:** Respect `@media (prefers-reduced-transparency: reduce)` by switching `.studio-glass` surfaces to opaque `#FFFFFF` with `backdrop-filter: none`.
- **Opaque glass fallbacks:** Guarantee readable UI even when `backdrop-filter` is unsupported or disabled.
- **Screen-reader clarity:** Pair status colors with text labels, label all form inputs with `<label htmlFor>`, announce form/API errors properly (`role="alert"`), and mark active navigation items with `aria-current="page"`.

### Performance & Compatibility [Finalized requirements]

- **Safari & Chrome compatibility:** Always include both `-webkit-backdrop-filter` and `backdrop-filter` for frosted glass surfaces. Test sticky frosted headers, dropdown stacking, and scrolling in both Safari (macOS/iOS) and Chrome.
- **Low-powered device efficiency (e.g., Apple M1 / 8 GB RAM and older laptops):**
  - Keep frosted glass strictly limited to the approved top-level surfaces (sidebar, top nav, floating toolbars, selected dropdowns).
  - Never nest `backdrop-filter` layers and avoid animating `backdrop-filter` or `blur()` radii.
  - Keep DOM size lean via backend pagination (`limit` 1–100, default `20`).
  - Avoid heavy client-side runtime libraries, WebGL, shaders, and external font downloads.
- **Responsive layout integrity:** Zero horizontal page overflow at `375px` mobile, `768px` tablet, `1024px` compact laptop, and `1440px` desktop widths (tables scroll internally inside `overflow-x-auto` containers).

---

## 9. Architecture Alignment

Verified against the current repository:

- **Next.js 16 App Router (`frontend/package.json`, `frontend/AGENTS.md`):**
  - Single root `src/app/layout.tsx` avoiding full page reloads across route groups (`(public)` and `(workspace)`).
  - Follow Next.js 16 bundled docs in `frontend/node_modules/next/dist/docs/` before implementing framework APIs (note: `middleware.ts` is deprecated and replaced by `proxy.ts` in Next.js 16).
- **TypeScript 5 (`frontend/tsconfig.json`):**
  - `strict: true`, `@/*` → `./src/*` path alias. Keep design-token helpers and component props strictly typed.
- **Tailwind CSS v4 (`frontend/postcss.config.mjs`, `frontend/src/app/globals.css`):**
  - CSS-first configuration via `@import "tailwindcss";` and `@theme inline { ... }`. No `tailwind.config.js` is required or present.
- **Current implementation status:**
  - [globals.css](file:///Users/saketh/Documents/Makerspace-Capstone/frontend/src/app/globals.css) defines the non-circular `--studio-*` source tokens, Tailwind v4 `@theme inline` mappings, `.studio-glass` / `.studio-glass-opaque` utilities, `.studio-tabular`, focus-visible rings, and reduced-motion/transparency rules.
  - [layout.tsx](file:///Users/saketh/Documents/Makerspace-Capstone/frontend/src/app/layout.tsx) consumes `bg-canvas text-foreground` in light mode (dark mode deferred).
  - [page.tsx](file:///Users/saketh/Documents/Makerspace-Capstone/frontend/src/app/page.tsx) remains the minimal starter page and will be updated when the visual prototype is built.
- **Backend contract alignment ([frontend-integration-handoff.md](file:///Users/saketh/Documents/Makerspace-Capstone/docs/handoff/frontend-integration-handoff.md)):**
  - Design strictly for the 71 verified FastAPI endpoints and 23 canonical permission codes.
  - Note: `frontend-integration-handoff.md` still references Vite (`VITE_API_BASE_URL`, port `5173`), whereas `frontend/` uses Next.js (port `3000`). Align backend `ALLOWED_ORIGINS` before Phase 2 API integration.

---

## 10. Open Decisions Requiring Confirmation & Visual Testing

1. **Frosted glass readability when content scrolls underneath:** Test `rgba(255, 255, 255, 0.30)` + `10px` blur on sticky headers and dropdown menus over real dense tables in Safari and Chrome before locking component styles.
2. **Dark mode palette:** Deferred until light mode is implemented and visually approved.
3. **Exact status hue tokens & Studio Blue hover/tint shades:** Confirm muted semantic status colors (`success`, `warning`, `danger`, `neutral`) and hover/pressed shades of `#345C85` during visual prototype review.
4. **First `shadcn/ui` primitives to adopt:** Confirm the initial minimal set (recommended: `dialog`, `dropdown-menu`, `popover`, `select`, `tooltip`, `tabs`) before installing Radix/helper dependencies.
5. **Backend/handoff port & framework alignment:** Align [frontend-integration-handoff.md](file:///Users/saketh/Documents/Makerspace-Capstone/docs/handoff/frontend-integration-handoff.md) and backend `ALLOWED_ORIGINS` (`5173`/Vite vs `3000`/Next.js) before Phase 2 API integration.
