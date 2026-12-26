import { LoginScreen } from "@/features/auth/components/login-screen";

export default function LoginPage() {
  return (
    <main className="flex min-h-screen items-center justify-center overflow-x-hidden px-4 py-8 sm:px-6 lg:px-8">
      <div className="pointer-events-none absolute inset-x-0 top-0 h-64 bg-accent-soft/30" aria-hidden="true" />

      <section
        aria-labelledby="login-heading"
        className="studio-glass relative w-full max-w-[420px] rounded-[12px] border px-6 py-7 shadow-[0_8px_24px_rgba(27,41,57,0.06)] sm:px-8 sm:py-8"
      >
        <div className="mb-8 flex items-center gap-2">
            <span
              className="flex h-8 w-8 items-center justify-center rounded-md bg-accent text-[12px] font-semibold text-accent-foreground"
              aria-hidden="true"
            >
              M
            </span>
            <div>
              <p className="text-[15px] font-semibold tracking-[-0.02em] text-foreground">
                Makerspace
              </p>
              <p className="text-[10px] font-semibold uppercase tracking-[0.14em] text-muted-strong">
                Studio
              </p>
            </div>
        </div>

        <LoginScreen />

        <p className="mt-8 text-center text-[11px] text-muted-strong">
          Makerspace Studio — Resource &amp; Operations Management
        </p>
      </section>
    </main>
  );
}
