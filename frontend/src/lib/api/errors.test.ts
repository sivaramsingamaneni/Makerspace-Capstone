import { describe, expect, it } from "vitest";
import { apiErrorFromResponse } from "./errors";

describe("API error normalization", () => {
  it("preserves HTTP status and categorizes common statuses", () => {
    expect(apiErrorFromResponse(401, {}).kind).toBe("unauthorized");
    expect(apiErrorFromResponse(403, {}).kind).toBe("forbidden");
    expect(apiErrorFromResponse(404, {}).kind).toBe("not-found");
    expect(apiErrorFromResponse(409, {}).kind).toBe("conflict");
    expect(apiErrorFromResponse(422, {}).kind).toBe("validation");
    expect(apiErrorFromResponse(429, {}).kind).toBe("rate-limited");
    expect(apiErrorFromResponse(503, {}).kind).toBe("server");
    expect(apiErrorFromResponse(418, {}).status).toBe(418);
  });

  it("only classifies exact CSRF details as CSRF errors", () => {
    expect(
      apiErrorFromResponse(403, { detail: "Missing CSRF token." }).kind,
    ).toBe("csrf");
    expect(
      apiErrorFromResponse(403, { detail: "Invalid CSRF token." }).kind,
    ).toBe("csrf");
    expect(
      apiErrorFromResponse(403, { detail: "Origin not allowed." }).kind,
    ).toBe("forbidden");
  });

  it("normalizes validation errors without retaining arbitrary values", () => {
    const secret = "synthetic-password-secret";
    const error = apiErrorFromResponse(422, {
      detail: [
        {
          loc: ["body", "password"],
          msg: secret,
          type: "value_error.password",
          input: secret,
          ctx: { secret },
        },
      ],
    });

    expect(error.details?.[0]).toEqual({
      location: ["body", "password"],
      message: "Request validation failed.",
    });
    expect(JSON.stringify(error)).not.toContain(secret);
  });

  it("rejects inherited validation codes", () => {
    for (const type of ["constructor", "toString", "__proto__", "hasOwnProperty"]) {
      const error = apiErrorFromResponse(422, {
        detail: [{ loc: ["body", "email"], type, msg: "secret" }],
      });

      expect(error.details?.[0].message).toBe("Request validation failed.");
      expect(error.details?.[0].type).toBeUndefined();
    }
  });

  it("preserves safe locations and recognized safe messages", () => {
    const error = apiErrorFromResponse(422, {
      detail: [
        {
          loc: ["body", "password"],
          type: "string_too_short",
          msg: "untrusted",
        },
      ],
    });

    expect(error.details?.[0]).toEqual({
      location: ["body", "password"],
      type: "string_too_short",
      message: "This value is too short.",
    });
  });

  it("accepts bounded numeric and IMF-fixdate Retry-After values only", () => {
    expect(apiErrorFromResponse(429, {}, "120").retryAfterSeconds).toBe(120);
    expect(
      apiErrorFromResponse(429, {}, "Wednesday, 21 Oct 2015 07:28:00 GMT")
        .retryAfterSeconds,
    ).toBeUndefined();
    expect(apiErrorFromResponse(429, {}, "synthetic-secret").retryAfterSeconds)
      .toBeUndefined();
  });

  it("never exposes arbitrary string details or server internals", () => {
    const secret = "synthetic-server-secret";

    for (const status of [401, 403, 500]) {
      const error = apiErrorFromResponse(status, { detail: secret });
      expect(error.message).not.toContain(secret);
      expect(JSON.stringify(error)).not.toContain(secret);
    }
  });
});
