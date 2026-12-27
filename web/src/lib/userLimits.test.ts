import { describe, expect, it } from "vitest";
import { USER_LIMITS, parseLimit } from "./userLimits";

describe("user limits", () => {
  it("mirrors the server bounds", () => {
    expect(USER_LIMITS.daily_minutes).toMatchObject({ min: 1, max: 240 });
    expect(USER_LIMITS.daily_new_concepts).toMatchObject({ min: 0, max: 50 });
    expect(USER_LIMITS.busy_minutes).toMatchObject({ min: 1, max: 60 });
  });

  it("accepts the edges", () => {
    expect(parseLimit("1", "daily_minutes")).toBe(1);
    expect(parseLimit("240", "daily_minutes")).toBe(240);
    expect(parseLimit("0", "daily_new_concepts")).toBe(0);
    expect(parseLimit(" 60 ", "busy_minutes")).toBe(60);
  });

  it("rejects one step outside, blanks and fractions", () => {
    expect(parseLimit("0", "daily_minutes")).toBeNull();
    expect(parseLimit("241", "daily_minutes")).toBeNull();
    expect(parseLimit("51", "daily_new_concepts")).toBeNull();
    expect(parseLimit("0", "busy_minutes")).toBeNull();
    expect(parseLimit("61", "busy_minutes")).toBeNull();
    expect(parseLimit("", "busy_minutes")).toBeNull();
    expect(parseLimit("2.5", "busy_minutes")).toBeNull();
  });
});
