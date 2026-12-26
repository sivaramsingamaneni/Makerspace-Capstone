import { describe, expect, it } from "vitest";
import {
  getDisplayName,
  getFirstName,
  getInitials,
  getProfileValue,
  getUserRoleLabels,
} from "./identity";

describe("authenticated identity presentation helpers", () => {
  it("derives initials safely from one or multiple names", () => {
    expect(getInitials("Ada Lovelace")).toBe("AL");
    expect(getInitials("Ada Byron Lovelace")).toBe("AL");
    expect(getInitials("Ada")).toBe("AD");
    expect(getInitials("  Ada   Lovelace  ")).toBe("AL");
    expect(getInitials("")).toBe("U");
  });

  it("provides honest fallbacks for missing identity fields", () => {
    expect(getDisplayName("")).toBe("Workspace member");
    expect(getFirstName(null)).toBe("Workspace member");
    expect(getProfileValue(undefined)).toBe("Not provided");
  });

  it("does not collapse multiple assigned roles", () => {
    const user = {
      id: "user-1",
      email: "ada@example.test",
      full_name: "Ada Lovelace",
      is_active: true,
    };
    expect(getUserRoleLabels(user, ["member", "project-lead"])).toEqual([
      "member",
      "project-lead",
    ]);
  });
});
