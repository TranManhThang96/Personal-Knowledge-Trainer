import { describe, expect, it } from "vitest";
import type { DayPlan, QueueCard } from "../api/types";
import { budgetText, newConceptCount, pausedNotice, planHeadline } from "./plan";

function item(question_id: number, reason: QueueCard["reason"]): QueueCard {
  return {
    question_id,
    concept_id: question_id,
    concept_title: `Concept ${question_id}`,
    topic_id: 1,
    topic_name: "Toán",
    format: "flashcard",
    mastery_level: 1,
    level: "easy",
    content: {},
    is_new: reason !== "due",
    due_at: null,
    reason,
  };
}

function plan(over: Partial<DayPlan> = {}): DayPlan {
  const items = over.items ?? [];
  return {
    budget_minutes: 15,
    estimated_minutes: 0,
    paused_new: false,
    count: items.length,
    items,
    ...over,
  };
}

describe("day plan wording", () => {
  it("counts only new_concept cards as new concepts", () => {
    const items = [
      item(1, "due"),
      item(2, "new_concept"),
      item(3, "next_level"),
      item(4, "new_concept"),
    ];
    expect(newConceptCount(plan({ items }))).toBe(2);
  });

  it("says the day is clear when there is nothing to study", () => {
    expect(planHeadline(plan())).toBe("Hôm nay không còn câu nào cần ôn");
  });

  it("gives minutes and count, and adds new concepts only when there are some", () => {
    const due = [item(1, "due"), item(2, "due")];
    expect(planHeadline(plan({ items: due, estimated_minutes: 1 }))).toBe(
      "Khoảng 1 phút · 2 câu",
    );
    const mixed = [item(1, "due"), item(2, "new_concept")];
    expect(planHeadline(plan({ items: mixed, estimated_minutes: 2 }))).toBe(
      "Khoảng 2 phút · 2 câu · 1 khái niệm mới",
    );
  });

  it("shows the budget of the chosen mode", () => {
    expect(budgetText(plan({ budget_minutes: 5 }))).toBe("Ngân sách 5 phút");
  });

  it("explains a paused day in neutral words, and says nothing otherwise", () => {
    expect(pausedNotice(plan())).toBeNull();
    const notice = pausedNotice(plan({ paused_new: true }));
    expect(notice).toBe(
      "Đang có nhiều câu đến hạn nên hôm nay chưa thêm khái niệm mới. Ôn xong phần này là quay lại bình thường.",
    );
  });
});
