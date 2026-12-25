import { ArrowUpRight, CalendarDays, Package, Users } from "lucide-react";
import {
  demoBookings,
  demoProjects,
  demoRequests,
  demoResources,
  type BookingDemo,
  type DemoStatus,
  type ProjectDemo,
  type RequestDemo,
  type ResourceDemo,
} from "./prototype-data";

function StatusLabel({ status }: { status: DemoStatus | ProjectDemo["status"] | BookingDemo["status"] }) {
  const labels: Record<string, string> = {
    pending: "Pending",
    active: "Active",
    approved: "Approved",
    reserved: "Reserved",
    on_hold: "On hold",
  };
  const tone =
    status === "active" || status === "approved"
      ? "text-success"
      : status === "pending" || status === "reserved"
        ? "text-warning"
        : "text-neutral";

  return (
    <span className={`inline-flex items-center gap-1.5 text-xs font-medium ${tone}`}>
      <span className="h-1.5 w-1.5 rounded-full bg-current" aria-hidden="true" />
      {labels[status]}
    </span>
  );
}

function SummaryStrip({ demoMode }: { demoMode: boolean }) {
  const values = demoMode
    ? [
        ["Resources tracked", "03", "Across 3 categories"],
        ["Requests to review", "03", "Needs attention"],
        ["Next booking", "10:00", "Form 3 · Today"],
      ]
    : [
        ["Resources tracked", "—", "Connect inventory"],
        ["Requests to review", "—", "Connect requests"],
        ["Next booking", "—", "Connect bookings"],
      ];

  return (
    <div className="mb-5 grid overflow-hidden rounded-lg border border-border bg-surface sm:grid-cols-3">
      {values.map(([label, value, detail], index) => (
        <div
          key={label}
          className={`flex items-center justify-between gap-4 px-4 py-4 sm:block sm:px-5 ${
            index > 0 ? "border-t border-border sm:border-l sm:border-t-0" : ""
          }`}
        >
          <div>
            <p className="text-xs font-medium text-muted-strong">{label}</p>
            <p className="mt-1 text-[11px] text-muted-strong">{detail}</p>
          </div>
          <p className="studio-tabular text-[22px] font-semibold leading-7 tracking-[-0.03em] text-foreground sm:mt-3">
            {value}
          </p>
        </div>
      ))}
    </div>
  );
}

function ResourcePanel({
  demoMode,
  resources,
}: {
  demoMode: boolean;
  resources: ResourceDemo[];
}) {
  return (
    <article className="rounded-xl border border-border bg-surface p-5 lg:p-6">
      <div className="flex items-start justify-between gap-4">
        <div>
          <p className="text-xs font-medium text-muted-strong">Inventory</p>
          <h3 className="mt-1 text-lg font-semibold tracking-[-0.02em] text-foreground">
            Resource availability
          </h3>
        </div>
        <Package
          size={19}
          strokeWidth={1.75}
          className="text-accent"
          aria-hidden="true"
        />
      </div>
      <div className="mt-5 border-t border-border">
        <div className="grid grid-cols-[minmax(0,1fr)_auto] gap-4 py-2.5 text-[10px] font-semibold uppercase tracking-[0.08em] text-muted-strong">
          <span>Resource</span>
          <span className="text-right">Available</span>
        </div>
        {demoMode ? resources.map((resource) => {
          const percentage = resource.onHand
            ? Math.round((resource.available / resource.onHand) * 100)
            : 0;
          return (
            <div
              key={resource.name}
              className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-4 border-t border-border/70 py-3"
            >
              <div className="min-w-0">
                <div className="flex items-baseline justify-between gap-3">
                  <p className="truncate text-sm font-medium text-foreground">
                    {resource.name}
                  </p>
                  <span className="hidden text-xs text-muted-strong sm:inline">
                    {resource.category}
                  </span>
                </div>
                <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-canvas">
                  <div
                    className="h-full rounded-full bg-accent"
                    style={{ width: `${percentage}%` }}
                    aria-hidden="true"
                  />
                </div>
                <p className="studio-tabular mt-1.5 text-[11px] text-muted-strong">
                  {demoMode
                    ? `${resource.onHand} on hand · ${resource.reserved} reserved · ${resource.unavailable} unavailable`
                    : "Quantity details unavailable"}
                </p>
              </div>
              <p className="studio-tabular text-right text-sm font-semibold text-foreground">
                {demoMode ? resource.available : "—"}
                <span className="ml-1 text-[11px] font-normal text-muted-strong">
                  {demoMode ? resource.unit : ""}
                </span>
              </p>
            </div>
          );
        }) : (
          <div className="border-t border-border/70 py-5">
            <p className="text-sm font-medium text-foreground">
              No inventory data connected
            </p>
            <p className="mt-1 text-xs text-muted-strong">
              Availability and quantity details will appear here.
            </p>
          </div>
        )}
      </div>
      {demoMode ? (
        <p className="mt-3 text-[11px] text-muted-strong">
          Available = on hand − reserved − unavailable
        </p>
      ) : null}
    </article>
  );
}

function RequestPanel({
  demoMode,
  requests,
}: {
  demoMode: boolean;
  requests: RequestDemo[];
}) {
  return (
    <article className="rounded-xl border border-accent/20 bg-accent-soft p-5 lg:p-6">
      <div className="flex items-start justify-between gap-4">
        <div>
          <p className="text-xs font-medium text-accent">Action queue</p>
          <h3 className="mt-1 text-lg font-semibold tracking-[-0.02em] text-foreground">
            Requests needing attention
          </h3>
        </div>
        <span className="studio-tabular text-2xl font-semibold leading-7 tracking-[-0.03em] text-accent">
          {demoMode ? "03" : "—"}
        </span>
      </div>
      <div className="mt-5 divide-y divide-accent/15 border-t border-accent/15">
        {demoMode ? requests.map((request) => (
          <div key={`${request.requester}-${request.resource}`} className="py-3">
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                <p className="truncate text-sm font-medium text-foreground">
                  {request.resource}
                </p>
                <p className="mt-1 text-xs text-muted-strong">
                  {request.requester} ·{" "}
                  <span className="studio-tabular">{request.quantity}</span>{" "}
                  requested
                </p>
              </div>
              <StatusLabel status={request.status} />
            </div>
            <p className="mt-2 text-[11px] text-muted-strong">{request.needed}</p>
          </div>
        )) : (
          <div className="py-5">
            <p className="text-sm font-medium text-foreground">
              No request data connected
            </p>
            <p className="mt-1 text-xs text-muted-strong">
              Items requiring review will appear here.
            </p>
          </div>
        )}
      </div>
    </article>
  );
}

function ProjectsPanel({
  demoMode,
  projects,
}: {
  demoMode: boolean;
  projects: ProjectDemo[];
}) {
  return (
    <article className="rounded-xl border border-border bg-surface p-5 lg:p-6">
      <div className="flex items-center justify-between gap-4">
        <div>
          <p className="text-xs font-medium text-muted-strong">Projects</p>
          <h3 className="mt-1 text-lg font-semibold tracking-[-0.02em] text-foreground">
            Project work
          </h3>
        </div>
        <Users size={19} strokeWidth={1.75} className="text-accent" aria-hidden="true" />
      </div>
      <div className="mt-5 divide-y divide-border border-t border-border">
        {demoMode ? projects.map((project) => (
          <div key={project.code} className="flex items-center gap-3 py-3">
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-2">
                <span className="font-mono text-[10px] text-muted-strong">{project.code}</span>
                <StatusLabel status={project.status} />
              </div>
              <p className="mt-1 truncate text-sm font-medium text-foreground">
                {project.title}
              </p>
            </div>
            <div className="shrink-0 text-right">
              <p className="text-xs text-muted-strong">{project.lead}</p>
              <p className="studio-tabular mt-1 text-[11px] text-muted-strong">
                Due {project.due}
              </p>
            </div>
          </div>
        )) : (
          <div className="py-5">
            <p className="text-sm font-medium text-foreground">
              No project data connected
            </p>
            <p className="mt-1 text-xs text-muted-strong">
              Active projects will appear here.
            </p>
          </div>
        )}
      </div>
    </article>
  );
}

function BookingsPanel({
  demoMode,
  bookings,
}: {
  demoMode: boolean;
  bookings: BookingDemo[];
}) {
  return (
    <article className="rounded-xl border border-border bg-surface p-5 lg:p-6">
      <div className="flex items-center justify-between gap-4">
        <div>
          <p className="text-xs font-medium text-muted-strong">Bookings</p>
          <h3 className="mt-1 text-lg font-semibold tracking-[-0.02em] text-foreground">
            Today in the shop
          </h3>
        </div>
        <CalendarDays size={19} strokeWidth={1.75} className="text-accent" aria-hidden="true" />
      </div>
      <div className="mt-5 divide-y divide-border border-t border-border">
        {demoMode ? bookings.map((booking) => (
          <div key={`${booking.time}-${booking.asset}`} className="flex gap-4 py-3">
            <p className="studio-tabular w-[82px] shrink-0 text-xs font-medium text-muted-strong">
              {booking.time}
            </p>
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm font-medium text-foreground">{booking.asset}</p>
              <p className="mt-1 truncate text-xs text-muted-strong">{booking.project}</p>
            </div>
            <StatusLabel status={booking.status} />
          </div>
        )) : (
          <div className="py-5">
            <p className="text-sm font-medium text-foreground">
              No booking data connected
            </p>
            <p className="mt-1 text-xs text-muted-strong">
              Upcoming machine bookings will appear here.
            </p>
          </div>
        )}
      </div>
    </article>
  );
}

export function OverviewDashboard({ demoMode }: { demoMode: boolean }) {
  return (
    <section aria-labelledby="dashboard-heading">
      <div className="mb-4 flex items-end justify-between gap-4">
        <div>
          <h2
            id="dashboard-heading"
            className="text-sm font-semibold tracking-[-0.01em] text-foreground"
          >
            Workshop pulse
          </h2>
        </div>
        {demoMode ? (
          <span className="inline-flex items-center gap-1.5 rounded-md border border-accent/20 bg-accent-soft px-2 py-1 text-[10px] font-semibold uppercase tracking-[0.08em] text-accent">
            Fictional demo
          </span>
        ) : null}
      </div>
      <SummaryStrip demoMode={demoMode} />
      <div className="grid gap-5 lg:grid-cols-[1.3fr_0.7fr]">
        <ResourcePanel demoMode={demoMode} resources={demoResources} />
        <RequestPanel demoMode={demoMode} requests={demoRequests} />
      </div>
      <div className="mt-5 grid gap-5 lg:grid-cols-2">
        <ProjectsPanel demoMode={demoMode} projects={demoProjects} />
        <BookingsPanel demoMode={demoMode} bookings={demoBookings} />
      </div>
      <div className="mt-4 flex items-center gap-2 text-[11px] text-muted-strong">
        <ArrowUpRight size={13} strokeWidth={1.75} aria-hidden="true" />
        <span>
          {demoMode
            ? "All content above is fictional demonstration data."
            : "No live data is connected. Unknown values remain unfilled."}
        </span>
      </div>
    </section>
  );
}
