import { describe, expect, it } from "vitest";
import type { ConceptInsight } from "../api/types";
import {
  MAX_MASTERY,
  conceptSummary,
  masteryLabel,
  masteryPercent,
} from "./concepts";

function concept(
  concept_id: number,
  mastery: number,
  has_blind_spot = false,
): ConceptInsight {
  return { concept_id, title: `C${concept_id}`, mastery, has_blind_spot };
}

describe("mastery wording", () => {
  it("names the four levels and the not-yet-solid state", () => {
    expect(masteryLabel(0)).toBe("Chưa vững mức nào");
    expect(masteryLabel(1)).toBe("Mức 1 · Nhận diện");
    expect(masteryLabel(2)).toBe("Mức 2 · Nhớ lại");
    expect(masteryLabel(3)).toBe("Mức 3 · Hiểu bản chất");
    expect(masteryLabel(4)).toBe("Mức 4 · Vận dụng");
  });

  it("does not break on the reserved level 5", () => {
    expect(masteryLabel(5)).toBe("Mức 5");
  });

  it("maps mastery to a bar percentage within 0..100", () => {
    expect(MAX_MASTERY).toBe(4);
    expect([0, 1, 2, 4, 5].map(masteryPercent)).toEqual([0, 25, 50, 100, 100]);
  });
});

describe("concept summary", () => {
  it("counts concepts and blind spots, and omits blind spots when there are none", () => {
    expect(conceptSummary([])).toBe("Chưa có khái niệm");
    expect(conceptSummary([concept(1, 0), concept(2, 3)])).toBe("2 khái niệm");
    expect(
      conceptSummary([concept(1, 0, true), concept(2, 3), concept(3, 1, true)]),
    ).toBe("3 khái niệm · 2 điểm mù");
  });
});
