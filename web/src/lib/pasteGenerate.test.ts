import { describe, expect, it } from "vitest";
import { FULL_SET_PRESET } from "./jobGroups";
import {
  LAST_TOPIC_KEY,
  canGenerate,
  pasteOutcome,
  presetGroups,
  readLastTopic,
  rememberTopic,
  type TopicStorage,
} from "./pasteGenerate";

function memory(initial: Record<string, string> = {}): TopicStorage & { data: Record<string, string> } {
  const data = { ...initial };
  return {
    data,
    getItem: (key) => data[key] ?? null,
    setItem: (key, value) => {
      data[key] = value;
    },
  };
}

describe("remembered topic", () => {
  it("round-trips the last topic used", () => {
    const storage = memory();
    rememberTopic(storage, 7);
    expect(storage.data[LAST_TOPIC_KEY]).toBe("7");
    expect(readLastTopic(storage, [3, 7, 9])).toBe("7");
  });

  it("is empty before anything was stored", () => {
    expect(readLastTopic(memory(), [1, 2])).toBe("");
  });

  it("ignores a topic that was deleted since", () => {
    expect(readLastTopic(memory({ [LAST_TOPIC_KEY]: "7" }), [1, 2])).toBe("");
  });

  it.each(["abc", "", "7.5", "-1", "1e3"])("ignores a garbage value %j", (value) => {
    expect(readLastTopic(memory({ [LAST_TOPIC_KEY]: value }), [7, 1000])).toBe("");
  });

  it("works without any storage and never throws when the storage does", () => {
    const broken: TopicStorage = {
      getItem: () => {
        throw new Error("denied");
      },
      setItem: () => {
        throw new Error("quota");
      },
    };
    expect(readLastTopic(null, [1])).toBe("");
    expect(readLastTopic(broken, [1])).toBe("");
    expect(() => rememberTopic(null, 1)).not.toThrow();
    expect(() => rememberTopic(broken, 1)).not.toThrow();
  });
});

describe("canGenerate", () => {
  it("needs pasted text, a topic and no request in flight", () => {
    expect(canGenerate({ text: "Lãi kép", topicId: "3", busy: false })).toBe(true);
    expect(canGenerate({ text: "   \n ", topicId: "3", busy: false })).toBe(false);
    expect(canGenerate({ text: "Lãi kép", topicId: "", busy: false })).toBe(false);
    expect(canGenerate({ text: "Lãi kép", topicId: "3", busy: true })).toBe(false);
  });
});

describe("presetGroups", () => {
  it("is the full set, as a copy callers may not corrupt", () => {
    const groups = presetGroups();
    expect(groups).toEqual(FULL_SET_PRESET);
    groups[0]!.count = 99;
    expect(FULL_SET_PRESET[0]!.count).toBe(5);
  });
});

describe("pasteOutcome", () => {
  it("keeps waiting while the job is queued or running", () => {
    expect(pasteOutcome({ status: "queued", candidate_count: 0, error: null })).toEqual({ kind: "waiting" });
    expect(pasteOutcome({ status: "running", candidate_count: 3, error: null })).toEqual({ kind: "waiting" });
  });

  it("opens the review when the job produced candidates", () => {
    expect(pasteOutcome({ status: "succeeded", candidate_count: 15, error: null })).toEqual({ kind: "review" });
  });

  it("does not open an empty review", () => {
    expect(pasteOutcome({ status: "succeeded", candidate_count: 0, error: null })).toEqual({ kind: "empty" });
  });

  it("reports why the job failed, with a fallback", () => {
    expect(pasteOutcome({ status: "failed", candidate_count: 2, error: "LLM timeout" })).toEqual({
      kind: "failed",
      message: "LLM timeout",
    });
    expect(pasteOutcome({ status: "failed", candidate_count: 0, error: null })).toEqual({
      kind: "failed",
      message: "không rõ",
    });
  });
});
