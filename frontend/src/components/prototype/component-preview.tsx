import { Check, ChevronDown, Search } from "lucide-react";

export function ComponentPreview() {
  return (
    <section
      aria-labelledby="component-preview-heading"
      className="mt-10 border-t border-border pt-8"
    >
      <div className="mb-4">
        <p className="text-[11px] font-semibold uppercase tracking-[0.14em] text-accent">
          Prototype-only
        </p>
        <h2
          id="component-preview-heading"
          className="mt-1 text-base font-semibold tracking-[-0.01em] text-foreground"
        >
          Component and interaction preview
        </h2>
        <p className="mt-1 text-sm text-muted-strong">
          Non-operational content for evaluating controls, focus, and sticky
          chrome readability.
        </p>
      </div>

      <div className="grid gap-4 xl:grid-cols-[1.05fr_0.95fr]">
        <div className="rounded-xl border border-border bg-surface p-5 lg:p-6">
          <div className="mb-5 flex items-center justify-between gap-4">
            <h3 className="text-sm font-semibold text-foreground">
              Control states
            </h3>
            <span className="text-xs text-muted-strong">Demonstration only</span>
          </div>
          <div className="grid gap-5 sm:grid-cols-2">
            <div className="space-y-4">
              <div>
                <p className="mb-2 text-xs font-medium text-muted-strong">
                  Buttons
                </p>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    className="inline-flex min-h-10 items-center justify-center gap-2 rounded-md bg-accent px-3.5 text-sm font-medium text-accent-foreground transition-colors hover:bg-accent/90"
                  >
                    <Check size={16} strokeWidth={1.75} aria-hidden="true" />
                    Primary
                  </button>
                  <button
                    type="button"
                    className="inline-flex min-h-10 items-center justify-center rounded-md border border-control-border bg-surface px-3.5 text-sm font-medium text-foreground transition-colors hover:bg-canvas"
                  >
                    Secondary
                  </button>
                </div>
              </div>
              <div>
                <label
                  htmlFor="preview-search"
                  className="mb-1.5 block text-xs font-medium text-muted-strong"
                >
                  Search field
                </label>
                <div className="relative">
                  <Search
                    size={16}
                    strokeWidth={1.75}
                    className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-muted-strong"
                    aria-hidden="true"
                  />
                  <input
                    id="preview-search"
                    type="search"
                    placeholder="Find a resource"
                    className="min-h-10 w-full rounded-md border border-control-border bg-surface pl-9 pr-3 text-sm text-foreground placeholder:text-muted-strong outline-none transition-shadow focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2"
                  />
                </div>
              </div>
            </div>
            <div className="space-y-4">
              <div>
                <label
                  htmlFor="preview-select"
                  className="mb-1.5 block text-xs font-medium text-muted-strong"
                >
                  Select field
                </label>
                <div className="relative">
                  <select
                    id="preview-select"
                    defaultValue="all"
                    className="min-h-10 w-full appearance-none rounded-md border border-control-border bg-surface px-3 pr-9 text-sm text-foreground outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2"
                  >
                    <option value="all">All resource types</option>
                    <option value="tools">Tools</option>
                    <option value="materials">Materials</option>
                  </select>
                  <ChevronDown
                    size={16}
                    strokeWidth={1.75}
                    className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-muted-strong"
                    aria-hidden="true"
                  />
                </div>
              </div>
              <div>
                <p className="mb-1.5 text-xs font-medium text-muted-strong">
                  Type hierarchy
                </p>
                <p className="text-lg font-semibold tracking-[-0.02em] text-foreground">
                  01,240.000
                </p>
                <p className="studio-tabular mt-1 text-xs text-muted-strong">
                  Tabular operational quantity
                </p>
              </div>
            </div>
          </div>
        </div>

        <div className="studio-glass rounded-xl border p-5 lg:p-6">
          <div className="mb-5 flex items-center justify-between gap-4">
            <h3 className="text-sm font-semibold text-foreground">
              Scroll test surface
            </h3>
            <span className="text-xs text-muted-strong">Frosted chrome</span>
          </div>
          <div className="max-h-[188px] overflow-y-auto rounded-lg border border-border bg-white/60">
            <div className="sticky top-0 z-10 border-b border-border bg-surface px-3 py-2 text-[11px] font-semibold uppercase tracking-[0.08em] text-muted-strong">
              Prototype content below sticky header
            </div>
            <div className="divide-y divide-border">
              {[
                "Workbench reservation — demonstration row",
                "3D printer material request — demonstration row",
                "Electronics bench allocation — demonstration row",
                "Laser cutter maintenance note — demonstration row",
                "Woodshop hand tools — demonstration row",
                "Safety inspection follow-up — demonstration row",
              ].map((row, index) => (
                <div
                  key={row}
                  className="flex items-center justify-between gap-4 px-3 py-3 text-sm"
                >
                  <span className="min-w-0 truncate text-foreground">{row}</span>
                  <span className="studio-tabular shrink-0 text-xs text-muted-strong">
                    0{index + 1}
                  </span>
                </div>
              ))}
            </div>
          </div>
          <p className="mt-3 text-xs leading-4 text-muted-strong">
            These rows are clearly labelled test content, not Makerspace
            records. Scroll this panel to inspect header contrast.
          </p>
        </div>
      </div>
    </section>
  );
}
