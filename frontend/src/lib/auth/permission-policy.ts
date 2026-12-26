export const CANONICAL_PERMISSIONS = [
  "users.read",
  "users.create",
  "users.manage_status",
  "roles.read",
  "roles.assign",
  "projects.create",
  "projects.read_all",
  "projects.approve",
  "projects.manage",
  "requests.create",
  "requests.read_all",
  "requests.review",
  "allocations.manage",
  "returns.record",
  "inventory.read",
  "bookings.create",
  "bookings.read_all",
  "bookings.manage",
  "damage.report",
  "damage.manage",
  "maintenance.manage",
  "audit.read",
  "reports.read",
  "documents.read",
  "documents.manage",
] as const;

export type CanonicalPermission = (typeof CANONICAL_PERMISSIONS)[number];

const canonicalPermissionSet = new Set<string>(CANONICAL_PERMISSIONS);

export type PermissionRequirement =
  | { kind: "authenticated" }
  | { kind: "permission"; permission: CanonicalPermission }
  | { kind: "anyOf"; permissions: readonly CanonicalPermission[] }
  | { kind: "allOf"; permissions: readonly CanonicalPermission[] };

export type WorkspaceRoutePolicy = {
  href: WorkspaceRoute;
  requirement: PermissionRequirement;
};

export const WORKSPACE_ROUTES = [
  "/",
  "/requests",
  "/allocations",
  "/bookings",
  "/projects",
  "/damage-reports",
  "/notifications",
  "/profile",
  "/inventory",
  "/maintenance",
  "/admin/users",
  "/admin/roles",
  "/admin/audit-logs",
  "/reports",
  "/knowledge",
] as const;

export type WorkspaceRoute = (typeof WORKSPACE_ROUTES)[number];

const authenticatedRequirement: PermissionRequirement = {
  kind: "authenticated",
};

const workspaceRoutePolicies: Record<WorkspaceRoute, WorkspaceRoutePolicy> = {
  "/": { href: "/", requirement: authenticatedRequirement },
  "/requests": { href: "/requests", requirement: authenticatedRequirement },
  "/allocations": {
    href: "/allocations",
    requirement: authenticatedRequirement,
  },
  "/bookings": { href: "/bookings", requirement: authenticatedRequirement },
  "/projects": { href: "/projects", requirement: authenticatedRequirement },
  "/damage-reports": {
    href: "/damage-reports",
    requirement: authenticatedRequirement,
  },
  "/notifications": {
    href: "/notifications",
    requirement: authenticatedRequirement,
  },
  "/profile": { href: "/profile", requirement: authenticatedRequirement },
  "/inventory": {
    href: "/inventory",
    requirement: { kind: "permission", permission: "inventory.read" },
  },
  "/maintenance": {
    href: "/maintenance",
    requirement: { kind: "permission", permission: "maintenance.manage" },
  },
  "/admin/users": {
    href: "/admin/users",
    requirement: { kind: "permission", permission: "users.read" },
  },
  "/admin/roles": {
    href: "/admin/roles",
    requirement: { kind: "permission", permission: "roles.read" },
  },
  "/admin/audit-logs": {
    href: "/admin/audit-logs",
    requirement: { kind: "permission", permission: "audit.read" },
  },
  "/reports": {
    href: "/reports",
    requirement: { kind: "permission", permission: "reports.read" },
  },
  "/knowledge": {
    href: "/knowledge",
    requirement: {
      kind: "anyOf",
      permissions: ["documents.read", "reports.read"],
    },
  },
};

function normalizePathname(pathname: string): string {
  if (pathname === "/") return pathname;
  const withoutTrailingSlash = pathname.replace(/\/+$/, "");
  return withoutTrailingSlash || "/";
}

export function isCanonicalPermission(value: string): value is CanonicalPermission {
  return canonicalPermissionSet.has(value);
}

export function isKnownWorkspaceRoute(pathname: string): pathname is WorkspaceRoute {
  return WORKSPACE_ROUTES.includes(normalizePathname(pathname) as WorkspaceRoute);
}

/**
 * Route policies intentionally match complete route paths. Unknown paths are
 * left to Next.js' not-found handling rather than being treated as workspace
 * routes by a permissive prefix fallback.
 */
export function getWorkspaceRoutePolicy(
  pathname: string,
): WorkspaceRoutePolicy | undefined {
  const normalizedPathname = normalizePathname(pathname);
  if (!isKnownWorkspaceRoute(normalizedPathname)) return undefined;
  return workspaceRoutePolicies[normalizedPathname];
}

export function isPermissionRequirementSatisfied(
  requirement: PermissionRequirement,
  userPermissions: readonly string[],
  isAuthenticated = true,
): boolean {
  if (!isAuthenticated) return false;

  switch (requirement.kind) {
    case "authenticated":
      return true;
    case "permission":
      return (
        isCanonicalPermission(requirement.permission) &&
        userPermissions.includes(requirement.permission)
      );
    case "anyOf":
      return (
        requirement.permissions.length > 0 &&
        requirement.permissions.some(
          (permission) =>
            isCanonicalPermission(permission) &&
            userPermissions.includes(permission),
        )
      );
    case "allOf":
      return (
        requirement.permissions.length > 0 &&
        requirement.permissions.every(
          (permission) =>
            isCanonicalPermission(permission) &&
            userPermissions.includes(permission),
        )
      );
  }
}

export function isWorkspaceRouteAuthorized(
  pathname: string,
  userPermissions: readonly string[],
  isAuthenticated = true,
): boolean {
  const policy = getWorkspaceRoutePolicy(pathname);
  return (
    policy !== undefined &&
    isPermissionRequirementSatisfied(
      policy.requirement,
      userPermissions,
      isAuthenticated,
    )
  );
}
