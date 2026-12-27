import type { DayPlan } from "../api/types";

export function newConceptCount(plan: DayPlan): number {
  return plan.items.filter((card) => card.reason === "new_concept").length;
}

export function planHeadline(plan: DayPlan): string {
  if (plan.count === 0) return "Hôm nay không còn câu nào cần ôn";
  const parts = [`Khoảng ${plan.estimated_minutes} phút`, `${plan.count} câu`];
  const fresh = newConceptCount(plan);
  if (fresh > 0) parts.push(`${fresh} khái niệm mới`);
  return parts.join(" · ");
}

export function budgetText(plan: DayPlan): string {
  return `Ngân sách ${plan.budget_minutes} phút`;
}

/** Neutral on purpose: a backlog is not a failure, so no warning tone or streak talk. */
export function pausedNotice(plan: DayPlan): string | null {
  return plan.paused_new
    ? "Đang có nhiều câu đến hạn nên hôm nay chưa thêm khái niệm mới. Ôn xong phần này là quay lại bình thường."
    : null;
}
