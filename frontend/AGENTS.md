<!-- BEGIN:nextjs-agent-rules -->

## This is NOT the Next.js you know

This version has breaking changes — APIs, conventions, and file structure may all differ from your training data. Read the relevant guide in `node_modules/next/dist/docs/` (resolved from this file's directory; in monorepos the `next` package may not be visible from the repo root) before writing any code. Heed deprecation notices.

This block is written and re-added by `next dev` — verify at `node_modules/next/dist/server/lib/generate-agent-files.js`. Removing it from a diff only re-creates the uncommitted change; committing it with your work keeps the tree clean.

<!-- END:nextjs-agent-rules -->

<!-- BEGIN:nextjs-agent-upgrade -->

## Next.js upgrade reminders

Upgrade reminders emitted by this project's installed Next.js CLI during `next dev` or `next build` are part of the `experimental.agentUpgrade` workflow. Follow these reminders' instructions while respecting user instructions declining upgrades.

<!-- END:nextjs-agent-upgrade -->

## Makerspace Studio Design System

Before creating or modifying any UI, layout, styling, or component files, read [`DESIGN.md`](./DESIGN.md) and follow the approved Makerspace Studio palette, semantic `--studio-*` / Tailwind tokens, unchanged `.studio-glass` values, native system sans-serif stack, `tabular-nums` for operational quantities, Lucide stroke width `1.75`, WCAG AA accessibility tokens, and listed anti-patterns. Keep dark mode deferred until its palette is approved.
