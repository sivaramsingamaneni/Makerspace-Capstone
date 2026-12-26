"use client";

import { UserCircle } from "lucide-react";
import { useAuth } from "@/providers/auth-provider";
import {
  getDisplayName,
  getInitials,
  getProfileValue,
  getUserRoleLabels,
} from "@/lib/auth/identity";

export function ProfilePage() {
  const { roles, user } = useAuth();
  const roleLabels = getUserRoleLabels(user, roles);

  return (
    <>
      <div className="mb-8">
        <p className="mb-2 text-xs font-medium tracking-[0.04em] text-muted-strong">
          Personal
        </p>
        <h1 className="text-[26px] font-semibold leading-8 tracking-[-0.03em] text-foreground">
          Your profile
        </h1>
        <p className="mt-1.5 max-w-xl text-sm text-muted-strong">
          Read-only identity details from your authenticated workspace session.
        </p>
      </div>

      <section
        aria-labelledby="profile-heading"
        className="rounded-xl border border-border bg-surface p-5 sm:p-8"
      >
        <div className="flex items-start gap-4 border-b border-border pb-6">
          <div
            className="flex h-12 w-12 shrink-0 items-center justify-center rounded-full bg-accent text-sm font-semibold text-accent-foreground"
            aria-hidden="true"
          >
            {getInitials(user?.full_name)}
          </div>
          <div className="min-w-0">
            <h2
              id="profile-heading"
              className="truncate text-lg font-semibold tracking-[-0.02em] text-foreground"
            >
              {getDisplayName(user?.full_name)}
            </h2>
            <p className="mt-1 truncate text-sm text-muted-strong">
              {getProfileValue(user?.email)}
            </p>
          </div>
        </div>

        <dl className="mt-6 grid gap-x-8 gap-y-5 sm:grid-cols-2">
          <div>
            <dt className="text-xs font-medium text-muted-strong">Full name</dt>
            <dd className="mt-1 text-sm text-foreground">
              {getProfileValue(user?.full_name)}
            </dd>
          </div>
          <div>
            <dt className="text-xs font-medium text-muted-strong">Email</dt>
            <dd className="mt-1 break-words text-sm text-foreground">
              {getProfileValue(user?.email)}
            </dd>
          </div>
          <div>
            <dt className="text-xs font-medium text-muted-strong">Department</dt>
            <dd className="mt-1 text-sm text-foreground">
              {getProfileValue(user?.department)}
            </dd>
          </div>
          <div>
            <dt className="text-xs font-medium text-muted-strong">
              Student or staff ID
            </dt>
            <dd className="mt-1 text-sm text-foreground">
              {getProfileValue(user?.student_or_staff_id)}
            </dd>
          </div>
          <div className="sm:col-span-2">
            <dt className="text-xs font-medium text-muted-strong">Assigned roles</dt>
            <dd className="mt-1 text-sm text-foreground">
              {roleLabels.length > 0 ? roleLabels.join(", ") : "No roles assigned"}
            </dd>
          </div>
        </dl>

        <div className="mt-7 flex items-start gap-3 rounded-lg border border-border bg-canvas px-4 py-3">
          <UserCircle
            size={18}
            strokeWidth={1.75}
            className="mt-0.5 shrink-0 text-accent"
            aria-hidden="true"
          />
          <p className="text-xs leading-5 text-muted-strong">
            Profile editing will be available in a future workspace update.
          </p>
        </div>
      </section>
    </>
  );
}
