import type { LucideIcon } from "lucide-react";

export function PageHeader({
  eyebrow,
  title,
  description,
  icon: Icon,
}: {
  eyebrow: string;
  title: string;
  description: string;
  icon?: LucideIcon;
}) {
  return (
    <header className="mb-8 flex items-start gap-4">
      {Icon ? (
        <span
          className="mt-1 flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border border-accent/20 bg-selected text-accent"
          aria-hidden="true"
        >
          <Icon size={20} strokeWidth={1.75} />
        </span>
      ) : null}
      <div>
        <p className="mb-2 text-xs font-medium tracking-[0.04em] text-muted-strong">
          {eyebrow}
        </p>
        <h1 className="text-[26px] font-semibold leading-8 tracking-[-0.03em] text-foreground">
          {title}
        </h1>
        <p className="mt-1.5 max-w-xl text-sm text-muted-strong">
          {description}
        </p>
      </div>
    </header>
  );
}
