import { describe, expect, it } from "vitest";
import {
  CANONICAL_PERMISSIONS,
  getWorkspaceRoutePolicy,
  isPermissionRequirementSatisfied,
  isWorkspaceRouteAuthorized,
} from "./permission-policy";

describe("permission policy", () => {
  it("contains all 25 canonical backend permissions", () => {
    expect(CANONICAL_PERMISSIONS).toHaveLength(25);
    expect(new Set(CANONICAL_PERMISSIONS).size).toBe(25);
  });

  it("keeps authenticated-only personal routes available without permissions", () => {
    for (const route of [
      "/",
      "/requests",
      "/allocations",
      "/bookings",
      "/projects",
      "/damage-reports",
      "/notifications",
      "/profile",
    ]) {
      expect(isWorkspaceRouteAuthorized(route, [], true)).toBe(true);
    }
  });

  it("defines an explicit policy for every workspace route", () => {
    expect([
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
    ].every((route) => getWorkspaceRoutePolicy(route) !== undefined)).toBe(true);
  });

  it("supports a 23-permission administrator snapshot without a role bypass", () => {
    const administratorWithMissingDocuments = CANONICAL_PERMISSIONS.filter(
      (permission) =>
        permission !== "documents.read" && permission !== "documents.manage",
    );

    expect(administratorWithMissingDocuments).toHaveLength(23);
    expect(isWorkspaceRouteAuthorized("/reports", administratorWithMissingDocuments, true)).toBe(true);
    expect(isWorkspaceRouteAuthorized("/knowledge", administratorWithMissingDocuments, true)).toBe(true);
    expect(
      isWorkspaceRouteAuthorized("/admin/users", ["admin"], true),
    ).toBe(false);
  });

  it("allows an administrator snapshot containing all 25 permissions", () => {
    expect(isWorkspaceRouteAuthorized("/knowledge", CANONICAL_PERMISSIONS, true)).toBe(true);
    expect(isWorkspaceRouteAuthorized("/admin/audit-logs", CANONICAL_PERMISSIONS, true)).toBe(true);
  });

  it("requires the exact permission for restricted routes", () => {
    expect(isWorkspaceRouteAuthorized("/inventory", ["inventory.read"], true)).toBe(true);
    expect(isWorkspaceRouteAuthorized("/inventory", ["inventory.read.extra"], true)).toBe(false);
    expect(isWorkspaceRouteAuthorized("/inventory", [], true)).toBe(false);
    expect(isWorkspaceRouteAuthorized("/inventory", ["inventory.read"], false)).toBe(false);
  });

  it("supports Knowledge with either read permission, but not management alone", () => {
    expect(isWorkspaceRouteAuthorized("/knowledge", ["documents.read"], true)).toBe(true);
    expect(isWorkspaceRouteAuthorized("/knowledge", ["reports.read"], true)).toBe(true);
    expect(isWorkspaceRouteAuthorized("/knowledge", ["documents.manage"], true)).toBe(false);
    expect(isWorkspaceRouteAuthorized("/knowledge", [], true)).toBe(false);
  });

  it("does not grant access based on a role name or unknown backend permission", () => {
    expect(isWorkspaceRouteAuthorized("/reports", ["admin"], true)).toBe(false);
    expect(isWorkspaceRouteAuthorized("/reports", ["reports.read.unknown"], true)).toBe(false);
    expect(isWorkspaceRouteAuthorized("/reports", ["unknown", "reports.read"], true)).toBe(true);
  });

  it("fails closed for empty any-of and all-of requirements", () => {
    expect(
      isPermissionRequirementSatisfied({ kind: "anyOf", permissions: [] }, [], true),
    ).toBe(false);
    expect(
      isPermissionRequirementSatisfied({ kind: "allOf", permissions: [] }, [], true),
    ).toBe(false);
  });

  it("does not let empty permissions grant restricted routes", () => {
    expect(isWorkspaceRouteAuthorized("/inventory", [], true)).toBe(false);
    expect(isWorkspaceRouteAuthorized("/maintenance", [], true)).toBe(false);
    expect(isWorkspaceRouteAuthorized("/admin/users", [], true)).toBe(false);
    expect(isWorkspaceRouteAuthorized("/admin/roles", [], true)).toBe(false);
    expect(isWorkspaceRouteAuthorized("/admin/audit-logs", [], true)).toBe(false);
    expect(isWorkspaceRouteAuthorized("/reports", [], true)).toBe(false);
    expect(isWorkspaceRouteAuthorized("/knowledge", [], true)).toBe(false);
  });

  it("does not apply a permissive prefix fallback to unknown paths", () => {
    expect(getWorkspaceRoutePolicy("/admin/users/other")).toBeUndefined();
    expect(getWorkspaceRoutePolicy("/not-a-workspace-route")).toBeUndefined();
    expect(getWorkspaceRoutePolicy("/reports/")).toMatchObject({ href: "/reports" });
  });
});
