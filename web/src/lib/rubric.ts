import type { StudyEvaluation } from "../api/types";

export const MAX_ANSWER_CHARS = 5000;

/** Tên hiển thị tiếng Việt cho từng tiêu chí; tên lạ (server thêm mới) giữ nguyên. */
export const CRITERION_LABELS: Record<string, string> = {
  accuracy: "Độ chính xác",
  understanding: "Hiểu bản chất",
  explanation: "Diễn đạt",
  completeness: "Đầy đủ",
  tradeoffs: "Đánh đổi",
};

export function criterionLabel(name: string): string {
  return CRITERION_LABELS[name] ?? name;
}

/** 7.5 -> "7,5", 6 -> "6"; max truyền vào thì thêm "/10". Không phụ thuộc ICU. */
export function formatScore(score: number, max?: number): string {
  const rounded = Math.round(score * 10) / 10;
  const text = Number.isInteger(rounded)
    ? String(rounded)
    : rounded.toFixed(1).replace(".", ",");
  return max === undefined ? text : `${text}/${Math.round(max * 10) / 10}`;
}

/** Grade chọn sẵn trong 4 nút: chỉ lấy từ gợi ý AI; nguồn khác hoặc không có thì null. */
export function suggestedGrade(
  evaluation: StudyEvaluation | null | undefined,
): StudyEvaluation["suggested_grade"] {
  if (!evaluation || evaluation.source !== "ai") return null;
  return evaluation.suggested_grade ?? null;
}

/** Lỗi của câu trả lời trước khi gửi (server cũng kiểm 1..5000 sau khi strip). */
export function answerError(text: string): string | null {
  const trimmed = text.trim();
  if (trimmed.length === 0) return "Nhập câu trả lời trước khi gửi.";
  if (trimmed.length > MAX_ANSWER_CHARS) {
    return `Câu trả lời dài quá ${MAX_ANSWER_CHARS} ký tự.`;
  }
  return null;
}
