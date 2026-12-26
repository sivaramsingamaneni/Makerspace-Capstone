import type { AuthUser } from "@/types/auth";

export function getDisplayName(fullName: string | null | undefined): string {
  const normalized = fullName?.trim();
  return normalized || "Workspace member";
}

export function getFirstName(fullName: string | null | undefined): string {
  const displayName = getDisplayName(fullName);
  return displayName === "Workspace member"
    ? displayName
    : (displayName.split(/\s+/)[0] ?? displayName);
}

export function getInitials(fullName: string | null | undefined): string {
  const normalized = fullName?.trim().replace(/\s+/g, " ");
  if (!normalized) return "U";

  const parts = normalized.split(" ");
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();

  return `${parts[0][0] ?? ""}${parts[parts.length - 1][0] ?? ""}`.toUpperCase();
}

export function getProfileValue(value: string | null | undefined): string {
  const normalized = value?.trim();
  return normalized || "Not provided";
}

export function getUserRoleLabels(user: AuthUser | null, roles: readonly string[]): string[] {
  if (!user) return [];
  return roles.filter((role) => role.trim()).map((role) => role.trim());
}
