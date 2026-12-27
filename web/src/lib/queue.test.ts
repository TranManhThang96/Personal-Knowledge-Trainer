import { describe, expect, it } from "vitest";
import type { QueueCard } from "../api/types";
import { groupByTopic, summarizeQueue, summaryText } from "./queue";

function card(
  question_id: number,
  reason: QueueCard["reason"],
  topic: [number, string] = [1, "Toán"],
): QueueCard {
  return {
    question_id,
    concept_id: question_id,
    concept_title: `Concept ${question_id}`,
    topic_id: topic[0],
    topic_name: topic[1],
    format: "flashcard",
    mastery_level: 1,
    level: "easy",
    content: {},
    is_new: reason !== "due",
    due_at: reason === "due" ? "2026-11-01T08:00:00Z" : null,
    reason,
  };
}

describe("queue summary", () => {
  it("counts every reason separately", () => {
    const cards = [
      card(1, "due"),
      card(2, "due"),
      card(3, "cross_check"),
      card(4, "next_level"),
      card(5, "new_concept"),
      card(6, "new_concept"),
    ];
    expect(summarizeQueue(cards)).toEqual({
      total: 6,
      due: 2,
      crossCheck: 1,
      nextLevel: 1,
      newConcept: 2,
    });
  });

  it("words the summary for each mix and skips empty parts", () => {
    const empty = { total: 0, due: 0, crossCheck: 0, nextLevel: 0, newConcept: 0 };
    expect(summaryText(empty)).toBe("Không còn thẻ nào hôm nay");
    expect(summaryText({ ...empty, total: 3, due: 3 })).toBe("3 đến hạn");
    expect(summaryText({ ...empty, total: 2, newConcept: 2 })).toBe("2 khái niệm mới");
    expect(
      summaryText({ total: 8, due: 2, crossCheck: 1, nextLevel: 2, newConcept: 3 }),
    ).toBe("2 đến hạn · 1 kiểm tra chéo · 2 câu mức tiếp theo · 3 khái niệm mới");
  });
});

describe("queue grouping", () => {
  it("counts due and new cards per topic, biggest topic first", () => {
    const math: [number, string] = [1, "Toán"];
    const english: [number, string] = [2, "Tiếng Anh"];
    const cards = [
      card(1, "new_concept", math),
      card(2, "due", english),
      card(3, "due", english),
      card(4, "next_level", english),
    ];
    expect(groupByTopic(cards)).toEqual([
      { topic_id: 2, topic_name: "Tiếng Anh", due: 2, fresh: 1 },
      { topic_id: 1, topic_name: "Toán", due: 0, fresh: 1 },
    ]);
  });

  it("breaks ties by topic name and returns nothing for an empty queue", () => {
    const a: [number, string] = [5, "Đầu tư"];
    const b: [number, string] = [6, "Toán"];
    expect(
      groupByTopic([card(1, "new_concept", b), card(2, "new_concept", a)]).map(
        (g) => g.topic_name,
      ),
    ).toEqual(["Đầu tư", "Toán"]);
    expect(groupByTopic([])).toEqual([]);
  });
});
