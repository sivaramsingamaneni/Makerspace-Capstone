"use client";

import { ComponentPreview } from "./component-preview";
import { OverviewDashboard } from "./overview-dashboard";
import { usePrototypeState } from "../layout/prototype-state";
import { useAuth } from "@/providers/auth-provider";
import { getDisplayName } from "@/lib/auth/identity";

export function OverviewPage() {
  const { demoMode, opaque, setDemoMode, setOpaque } = usePrototypeState();
  const { user } = useAuth();
  const displayName = getDisplayName(user?.full_name);

  return (
    <>
      <div className="mb-8 flex flex-col justify-between gap-5 sm:flex-row sm:items-end">
        <div>
          <p className="mb-2 text-xs font-medium tracking-[0.04em] text-muted-strong">
            Workshop overview
          </p>
          <h1 className="text-[26px] font-semibold leading-8 tracking-[-0.03em] text-foreground">
            Good morning, {displayName}
          </h1>
          <p className="mt-1.5 max-w-xl text-sm text-muted-strong">
            A focused view of resources, requests, projects, and bookings.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <label className="flex items-center gap-2 text-xs text-muted-strong">
            <span>Demo data</span>
            <button
              type="button"
              role="switch"
              aria-label={demoMode ? "Hide fictional demo data" : "Show fictional demo data"}
              aria-checked={demoMode}
              onClick={() => setDemoMode(!demoMode)}
              className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full border transition-colors ${
                demoMode
                  ? "border-accent bg-accent"
                  : "border-control-border bg-surface"
              }`}
            >
              <span className="sr-only">
                {demoMode ? "Hide fictional demo data" : "Show fictional demo data"}
              </span>
              <span
                className={`h-4 w-4 rounded-full bg-white shadow-sm transition-transform ${
                  demoMode ? "translate-x-6" : "translate-x-1"
                }`}
                aria-hidden="true"
              />
            </button>
            <span className="font-medium text-foreground">
              {demoMode ? "On" : "Off"}
            </span>
          </label>
          <span className="h-4 border-l border-border" aria-hidden="true" />
          <label className="flex items-center gap-2 text-xs text-muted-strong">
            <span>Surface</span>
            <button
              type="button"
              role="switch"
              aria-checked={opaque}
              onClick={() => setOpaque(!opaque)}
              className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full border transition-colors ${
                opaque
                  ? "border-accent bg-accent"
                  : "border-control-border bg-surface"
              }`}
            >
              <span className="sr-only">
                {opaque ? "Use frosted surfaces" : "Use opaque surfaces"}
              </span>
              <span
                className={`h-4 w-4 rounded-full bg-white shadow-sm transition-transform ${
                  opaque ? "translate-x-6" : "translate-x-1"
                }`}
                aria-hidden="true"
              />
            </button>
            <span className="font-medium text-foreground">
              {opaque ? "Opaque" : "Frosted"}
            </span>
          </label>
        </div>
      </div>
      <OverviewDashboard demoMode={demoMode} />
      <ComponentPreview />
    </>
  );
}
