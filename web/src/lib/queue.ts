import type { QueueCard } from "../api/types";

// The server already returns cards in study order, interleaved across topics
// and concepts. Do not re-sort them here: that would undo the interleaving.

export interface QueueSummary {
  total: number;
  due: number;
  crossCheck: number;
  nextLevel: number;
  newConcept: number;
}

export function summarizeQueue(cards: readonly QueueCard[]): QueueSummary {
  const count = (reason: QueueCard["reason"]) =>
    cards.filter((card) => card.reason === reason).length;
  return {
    total: cards.length,
    due: count("due"),
    crossCheck: count("cross_check"),
    nextLevel: count("next_level"),
    newConcept: count("new_concept"),
  };
}

export function summaryText(summary: QueueSummary): string {
  if (summary.total === 0) return "Không còn thẻ nào hôm nay";
  const parts: string[] = [];
  if (summary.due > 0) parts.push(`${summary.due} đến hạn`);
  if (summary.crossCheck > 0) parts.push(`${summary.crossCheck} kiểm tra chéo`);
  if (summary.nextLevel > 0) parts.push(`${summary.nextLevel} câu mức tiếp theo`);
  if (summary.newConcept > 0) parts.push(`${summary.newConcept} khái niệm mới`);
  return parts.join(" · ");
}

export interface TopicGroup {
  topic_id: number;
  topic_name: string;
  due: number;
  fresh: number;
}

/** Per-topic counts, biggest first, ties by name. Used by the Today screen. */
export function groupByTopic(cards: readonly QueueCard[]): TopicGroup[] {
  const groups = new Map<number, TopicGroup>();
  for (const card of cards) {
    const group = groups.get(card.topic_id) ?? {
      topic_id: card.topic_id,
      topic_name: card.topic_name,
      due: 0,
      fresh: 0,
    };
    if (card.is_new) group.fresh += 1;
    else group.due += 1;
    groups.set(card.topic_id, group);
  }
  return [...groups.values()].sort(
    (a, b) =>
      b.due + b.fresh - (a.due + a.fresh) ||
      a.topic_name.localeCompare(b.topic_name, "vi"),
  );
}
