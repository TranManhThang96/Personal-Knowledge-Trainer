import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import {
  FORMATS,
  FULL_SET_PRESET,
  MASTERY_LEVELS,
  MAX_GROUP_COUNT,
  MAX_JOB_QUESTIONS,
  newRow,
  presetRows,
  validateGroups,
  type GroupRow,
} from "./jobGroups";
import { LEVELS } from "./levels";

const row = (key: number, patch: Partial<GroupRow> = {}): GroupRow => ({
  key,
  format: "flashcard",
  mastery: 1,
  level: "easy",
  count: "1",
  ...patch,
});

describe("preset", () => {
  it("is exactly the full set from the spec", () => {
    expect(FULL_SET_PRESET).toEqual([
      { format: "flashcard", mastery_level: 1, level: "easy", count: 5 },
      { format: "mcq", mastery_level: 2, level: "medium", count: 5 },
      { format: "short_answer", mastery_level: 3, level: "medium", count: 3 },
      { format: "scenario", mastery_level: 4, level: "hard", count: 2 },
    ]);
  });

  it("fills the table with four valid rows totalling 15", () => {
    const check = validateGroups(presetRows());
    expect(check.ok).toBe(true);
    expect(check.total).toBe(15);
    expect(check.payload).toEqual(FULL_SET_PRESET);
  });
});

describe("validateGroups mirrors the backend rules", () => {
  it("needs at least one group", () => {
    const check = validateGroups([]);
    expect(check.ok).toBe(false);
    expect(check.error).toMatch(/ít nhất một nhóm/);
  });

  it.each(["", "0", "51", "-1", "2.5", "abc"])("rejects count %j on its row", (count) => {
    const check = validateGroups([row(1, { count })]);
    expect(check.ok).toBe(false);
    expect(check.rowErrors[1]).toMatch(/1\.\.50/);
  });

  it("accepts the boundary counts 1 and 50", () => {
    expect(validateGroups([row(1, { count: "1" })]).ok).toBe(true);
    expect(validateGroups([row(1, { count: "50" })]).ok).toBe(true);
  });

  it("flags the second row of a repeated (format, mastery, level) triple", () => {
    const check = validateGroups([row(1), row(2), row(3, { level: "hard" })]);
    expect(check.ok).toBe(false);
    expect(check.rowErrors).toEqual({ 2: expect.stringMatching(/Trùng/) });
  });

  it("allows the same format at another mastery level or difficulty", () => {
    expect(validateGroups([row(1), row(2, { mastery: 2 }), row(3, { level: "hard" })]).ok).toBe(true);
  });

  it("rejects a total above 50 without blaming a single row", () => {
    const check = validateGroups([
      row(1, { count: "30" }),
      row(2, { format: "mcq", mastery: 2, count: "21" }),
    ]);
    expect(check.ok).toBe(false);
    expect(check.total).toBe(51);
    expect(check.error).toMatch(/51/);
    expect(check.rowErrors).toEqual({});
  });

  it("honours a lower server limit", () => {
    const rows = [row(1, { count: "10" })];
    expect(validateGroups(rows, 10).ok).toBe(true);
    expect(validateGroups(rows, 9).ok).toBe(false);
  });

  it("starts a new row as a valid mcq group", () => {
    expect(validateGroups([newRow(7)]).ok).toBe(true);
  });
});

describe("constants stay in step with the API schema", () => {
  const schema = JSON.parse(
    readFileSync(new URL("../../../docs/architecture/openapi.json", import.meta.url), "utf8"),
  ).components.schemas as Record<string, any>;
  const name = Object.keys(schema).find((key) => key.startsWith("GenerationGroup"));
  const group = schema[name ?? ""]?.properties;

  it("exposes the GenerationGroup schema", () => {
    expect(name).toBeDefined();
  });

  it("uses the same formats, mastery levels, levels and count limits", () => {
    expect([...FORMATS]).toEqual(group.format.enum);
    expect([...MASTERY_LEVELS]).toEqual(group.mastery_level.enum);
    expect([...LEVELS]).toEqual(group.level.enum);
    expect(group.count.minimum).toBe(1);
    expect(group.count.maximum).toBe(MAX_GROUP_COUNT);
    expect(MAX_JOB_QUESTIONS).toBe(50);
  });
});
