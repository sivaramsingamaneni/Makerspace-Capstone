import Link from "next/link";

export function AccessDenied() {
  return (
    <section
      className="flex min-h-[min(60vh,520px)] items-center justify-center px-4 py-8 sm:px-6"
      aria-labelledby="workspace-access-denied-heading"
    >
      <section className="w-full max-w-[420px] rounded-[12px] border border-border bg-surface px-6 py-7 text-center shadow-[0_4px_16px_rgba(27,41,57,0.04)] sm:px-8 sm:py-8">
        <h1
          id="workspace-access-denied-heading"
          className="text-lg font-semibold tracking-[-0.02em] text-foreground"
        >
          Access denied
        </h1>
        <p className="mt-2 text-sm leading-6 text-muted-strong">
          Your account does not have permission to open this workspace module.
        </p>
        <Link
          href="/"
          className="mt-6 inline-flex min-h-10 items-center justify-center rounded-md bg-accent px-4 text-sm font-medium text-accent-foreground transition-colors hover:bg-accent-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2"
        >
          Return to overview
        </Link>
      </section>
    </section>
  );
}
