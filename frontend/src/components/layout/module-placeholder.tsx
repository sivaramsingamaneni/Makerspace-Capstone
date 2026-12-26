import { CircleDashed } from "lucide-react";
import type { NavigationItem } from "./navigation-config";
import { PageHeader } from "./page-header";

export function ModulePlaceholder({
  item,
}: {
  item: NavigationItem;
}) {
  const isPlanned = item.status === "planned";

  return (
    <>
      <PageHeader
        eyebrow={item.group}
        title={item.pageTitle}
        description={item.description}
        icon={item.icon}
      />
      <section
        aria-labelledby={`${item.href.slice(1).replaceAll("/", "-")}-status`}
        className="rounded-xl border border-border bg-surface p-6 sm:p-8"
      >
        <div className="flex max-w-2xl items-start gap-4">
          <CircleDashed
            size={22}
            strokeWidth={1.75}
            className="mt-0.5 shrink-0 text-accent"
            aria-hidden="true"
          />
          <div>
            <h2
              id={`${item.href.slice(1).replaceAll("/", "-")}-status`}
              className="text-base font-semibold text-foreground"
            >
              {isPlanned
                ? "Planned module"
                : "Frontend module skeleton"}
            </h2>
            <p className="mt-2 text-sm leading-6 text-muted-strong">
              {isPlanned
                ? item.backendSupported
                  ? "This frontend route reserves the workspace for a future capability. Backend APIs exist, but their frontend integration is not implemented yet."
                  : "This route reserves the workspace for a future capability. No backend endpoint is documented for this module yet."
                : "The route and workspace context are ready. Data loading, permissions, and workflow interactions will be connected in a later implementation step."}
            </p>
            <p className="mt-4 text-xs font-medium uppercase tracking-[0.08em] text-accent">
              {isPlanned
                ? "Planned — not connected"
                : item.backendSupported
                  ? "Backend-supported — integration pending"
                  : "Not connected"}
            </p>
          </div>
        </div>
      </section>
    </>
  );
}
