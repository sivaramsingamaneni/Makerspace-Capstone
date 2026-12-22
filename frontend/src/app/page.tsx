export default function HomePage() {
  return (
    <main className="mx-auto flex min-h-screen max-w-3xl flex-col items-center justify-center px-6 py-16 text-center">
      <p className="mb-3 rounded-full border border-zinc-200 bg-white px-3 py-1 text-xs font-medium uppercase tracking-wider text-zinc-600 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-400">
        Makerspace V2
      </p>
      <h1 className="text-3xl font-semibold tracking-tight sm:text-4xl">
        Frontend Foundation Ready
      </h1>
      <p className="mt-4 max-w-xl text-base leading-relaxed text-zinc-600 dark:text-zinc-400">
        Integrated Resource Planning and Operations Management System.
        Initialized with Next.js App Router, TypeScript, Tailwind CSS, and
        ESLint.
      </p>
      <div className="mt-8 grid w-full max-w-md grid-cols-2 gap-3 text-left text-sm">
        <div className="rounded-lg border border-zinc-200 bg-white p-3.5 dark:border-zinc-800 dark:bg-zinc-900">
          <span className="font-medium">Status</span>
          <p className="mt-1 text-zinc-500 dark:text-zinc-400">
            Starter shell only
          </p>
        </div>
        <div className="rounded-lg border border-zinc-200 bg-white p-3.5 dark:border-zinc-800 dark:bg-zinc-900">
          <span className="font-medium">Next Step</span>
          <p className="mt-1 text-zinc-500 dark:text-zinc-400">
            API client &amp; auth
          </p>
        </div>
      </div>
    </main>
  );
}
