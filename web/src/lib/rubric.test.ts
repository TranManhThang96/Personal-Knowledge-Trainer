import { describe, expect, it } from "vitest";
import type { StudyEvaluation } from "../api/types";
import {
  MAX_ANSWER_CHARS,
  answerError,
  criterionLabel,
  formatScore,
  suggestedGrade,
} from "./rubric";

const AI: StudyEvaluation = {
  source: "ai",
  total_score: 6.5,
  suggested_grade: "good",
  feedback: "Thiếu ý chính.",
  criteria: [
    { name: "accuracy", score: 8, max: 10, rationale: "Đúng" },
    { name: "understanding", score: 7, max: 10, rationale: "Hiểu" },
    { name: "explanation", score: 6, max: 10, rationale: "Rõ" },
    { name: "completeness", score: 5, max: 10, rationale: "Thiếu ý" },
  ],
};

describe("rubric", () => {
  it("labels the five criteria in Vietnamese and keeps an unknown name visible", () => {
    expect(
      ["accuracy", "understanding", "explanation", "completeness", "tradeoffs"].map(
        criterionLabel,
      ),
    ).toEqual(["Độ chính xác", "Hiểu bản chất", "Diễn đạt", "Đầy đủ", "Đánh đổi"]);
    expect(criterionLabel("style")).toBe("style");
  });

  it("formats a score with a Vietnamese decimal comma and calmer whole numbers", () => {
    expect(formatScore(7.5)).toBe("7,5");
    expect(formatScore(6)).toBe("6");
    expect(formatScore(8.25)).toBe("8,3");
    expect(formatScore(6.5, 10)).toBe("6,5/10");
    expect(formatScore(10, 10)).toBe("10/10");
  });

  it("preselects the suggested grade only from an AI evaluation", () => {
    expect(suggestedGrade(AI)).toBe("good");
    expect(suggestedGrade({ ...AI, suggested_grade: null })).toBeNull();
    expect(suggestedGrade(null)).toBeNull();
  });

  it("rejects an empty or overlong answer before it is posted", () => {
    expect(answerError("   ")).toBe("Nhập câu trả lời trước khi gửi.");
    expect(answerError("a".repeat(MAX_ANSWER_CHARS))).toBeNull();
    expect(answerError("a".repeat(MAX_ANSWER_CHARS + 1))).toContain("5000");
    expect(MAX_ANSWER_CHARS).toBe(5000);
  });
});
