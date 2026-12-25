import Link from "next/link";
import { CircleHelp } from "lucide-react";

export default function NotFound() {
  return (
    <main className="flex min-h-screen items-center justify-center bg-canvas px-6 py-12">
      <section className="w-full max-w-md rounded-xl border border-border bg-surface p-8 text-center">
        <CircleHelp
          size={28}
          strokeWidth={1.75}
          className="mx-auto text-accent"
          aria-hidden="true"
        />
        <h1 className="mt-4 text-xl font-semibold text-foreground">
          Page not found
        </h1>
        <p className="mt-2 text-sm leading-6 text-muted-strong">
          This workspace address does not match an available route.
        </p>
        <Link
          href="/"
          className="mt-6 inline-flex min-h-10 items-center justify-center rounded-md bg-accent px-4 text-sm font-medium text-accent-foreground hover:bg-accent-hover"
        >
          Return to overview
        </Link>
      </section>
    </main>
  );
}
