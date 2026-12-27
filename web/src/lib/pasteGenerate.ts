import type { Job } from "../api/types";
import { FULL_SET_PRESET, type GroupPayload } from "./jobGroups";

export const LAST_TOPIC_KEY = "quizz.admin.lastTopic";

export type TopicStorage = Pick<Storage, "getItem" | "setItem">;

/** Last topic Paste & Generate used, as a select value; "" when unusable or deleted. */
export function readLastTopic(storage: TopicStorage | null, topicIds: readonly number[]): string {
  let raw: string | null = null;
  try {
    raw = storage?.getItem(LAST_TOPIC_KEY) ?? null;
  } catch {
    return "";
  }
  if (raw === null || !/^\d+$/.test(raw)) return "";
  return topicIds.includes(Number(raw)) ? raw : "";
}

/** Best effort: private mode or a full quota must not block generating. */
export function rememberTopic(storage: TopicStorage | null, topicId: number): void {
  try {
    storage?.setItem(LAST_TOPIC_KEY, String(topicId));
  } catch {
    // ignored on purpose
  }
}

export function canGenerate(input: { text: string; topicId: string; busy: boolean }): boolean {
  return !input.busy && input.text.trim() !== "" && input.topicId !== "";
}

export function presetGroups(): GroupPayload[] {
  return FULL_SET_PRESET.map((group) => ({ ...group }));
}

export type PasteOutcome =
  | { kind: "waiting" }
  | { kind: "review" }
  | { kind: "empty" }
  | { kind: "failed"; message: string };

/** What the Paste & Generate box does with the job it is polling. */
export function pasteOutcome(job: Pick<Job, "status" | "candidate_count" | "error">): PasteOutcome {
  if (job.status === "queued" || job.status === "running") return { kind: "waiting" };
  if (job.status === "failed") return { kind: "failed", message: job.error ?? "không rõ" };
  return job.candidate_count > 0 ? { kind: "review" } : { kind: "empty" };
}
