import { describe, expect, it } from "vitest";
import type { Candidate } from "../api/types";
import {
  buildCommitConcepts,
  candidateTitle,
  commitProblems,
  defaultChoice,
  excludeBlocking,
  groupByConcept,
  groupState,
  initialSelection,
  selectAll,
  setGroupSelected,
  similarCandidateId,
  type CandidateDraft,
  type ConceptChoice,
} from "./candidates";

function candidate(id: number, key: string, patch: Partial<Candidate> = {}): Candidate {
  return {
    id,
    job_id: 1,
    format: "flashcard",
    mastery_level: 1,
    level: "easy",
    concept_title: `Concept ${key}`,
    concept_summary: `Tóm tắt ${key}`,
    concept_key: key,
    content: { front: `Câu ${id}`, back: "x" },
    content_hash: `h${id}`,
    status: "pending",
    similar: [],
    similarity: null,
    blocking: false,
    question_id: null,
    ...patch,
  } as Candidate;
}

const list = [
  candidate(1, "a"),
  candidate(2, "b"),
  candidate(3, "a", { format: "mcq", mastery_level: 2 }),
  candidate(4, "a", { blocking: true }),
];

describe("groupByConcept", () => {
  it("groups by concept_key in first-seen order, keeping the first title and summary", () => {
    const groups = groupByConcept([
      candidate(1, "a", { concept_title: "Lãi kép" }),
      candidate(2, "b"),
      candidate(3, "a", { concept_title: "lãi  kép (bản khác)" }),
    ]);

    expect(groups.map((g) => [g.key, g.title, g.candidates.map((c) => c.id)])).toEqual([
      ["a", "Lãi kép", [1, 3]],
      ["b", "Concept b", [2]],
    ]);
  });

  it("returns nothing for no candidates", () => {
    expect(groupByConcept([])).toEqual([]);
  });
});

describe("selection", () => {
  it("starts with every pending, non-duplicate candidate selected", () => {
    const withSaved = [...list, candidate(5, "b", { status: "saved" })];
    expect([...initialSelection(withSaved)].sort()).toEqual([1, 2, 3]);
  });

  it("selects or clears one concept without touching the others", () => {
    const groups = groupByConcept(list);
    const cleared = setGroupSelected(new Set([1, 2, 3]), groups[0]!, false);
    expect([...cleared]).toEqual([2]);
    const filled = setGroupSelected(cleared, groups[0]!, true);
    expect([...filled].sort()).toEqual([1, 2, 3, 4]);
  });

  it("reports all, some or none for a concept header checkbox", () => {
    const group = groupByConcept(list)[0]!;
    expect(groupState(group, new Set([1, 3, 4]))).toBe("all");
    expect(groupState(group, new Set([1]))).toBe("some");
    expect(groupState(group, new Set([2]))).toBe("none");
  });

  it("bulk include selects every pending candidate and bulk exclude drops the duplicates", () => {
    expect([...selectAll(list)].sort()).toEqual([1, 2, 3, 4]);
    expect([...excludeBlocking(new Set([1, 2, 3, 4]), list)].sort()).toEqual([1, 2, 3]);
  });
});

describe("buildCommitConcepts", () => {
  const groups = groupByConcept(list);

  it("sends a new concept with its questions and the include flags", () => {
    const body = buildCommitConcepts(groups, new Map(), new Set([1, 3]), new Set(), new Map());

    expect(body).toEqual([
      {
        concept: { title: "Concept a", summary: "Tóm tắt a" },
        questions: [
          { candidate_id: 1, include: true, force: false },
          { candidate_id: 3, include: true, force: false },
          { candidate_id: 4, include: false, force: false },
        ],
      },
      {
        concept: { title: "Concept b", summary: "Tóm tắt b" },
        questions: [{ candidate_id: 2, include: false, force: false }],
      },
    ]);
  });

  it("sends the edited title and summary, trimmed", () => {
    const choices = new Map<string, ConceptChoice>([
      ["a", { mode: "new", title: "  Lãi kép  ", summary: "Lãi trên lãi" }],
    ]);

    const body = buildCommitConcepts(groups, choices, new Set([1]), new Set(), new Map());

    expect(body[0]!.concept).toEqual({ title: "Lãi kép", summary: "Lãi trên lãi" });
  });

  it("points at an existing concept by id and drops the draft title", () => {
    const choices = new Map<string, ConceptChoice>([["a", { mode: "existing", id: 12 }]]);

    const body = buildCommitConcepts(groups, choices, new Set([1]), new Set(), new Map());

    expect(body[0]!.concept).toEqual({ id: 12 });
  });

  it("falls back to the draft title when an unselected concept was left blank", () => {
    const choices = new Map<string, ConceptChoice>([["b", { mode: "new", title: "   ", summary: "" }]]);

    const body = buildCommitConcepts(groups, choices, new Set([1]), new Set(), new Map());

    expect(body[1]!.concept).toEqual({ title: "Concept b", summary: "" });
  });

  it("carries an unsaved edit and a force flag so Lưu does not drop them", () => {
    const drafts = new Map<number, CandidateDraft>([
      [3, { mastery_level: 3, level: "hard", content: { prompt: "sửa" } }],
    ]);

    const body = buildCommitConcepts(groups, new Map(), new Set([1, 3]), new Set([3]), drafts);

    expect(body[0]!.questions[1]).toEqual({
      candidate_id: 3,
      include: true,
      force: true,
      mastery_level: 3,
      level: "hard",
      content: { prompt: "sửa" },
    });
  });

  it("leaves already saved candidates out of the payload", () => {
    const body = buildCommitConcepts(
      groupByConcept([candidate(1, "a"), candidate(2, "a", { status: "saved" })]),
      new Map(),
      new Set([1]),
      new Set(),
      new Map(),
    );

    expect(body[0]!.questions.map((q) => q.candidate_id)).toEqual([1]);
  });
});

describe("commitProblems", () => {
  const groups = groupByConcept(list);

  it("accepts the defaults", () => {
    expect(commitProblems(groups, new Map(), new Set([1, 2]))).toEqual([]);
  });

  it("asks for a title only for a new concept that has selected questions", () => {
    const blank = new Map<string, ConceptChoice>([
      ["a", { mode: "new", title: " ", summary: "" }],
      ["b", { mode: "new", title: " ", summary: "" }],
    ]);

    expect(commitProblems(groups, blank, new Set([1]))).toEqual(['Concept "Concept a" cần có tên.']);
  });

  it("rejects an over-long title or summary", () => {
    const long = new Map<string, ConceptChoice>([
      ["a", { mode: "new", title: "x".repeat(201), summary: "" }],
      ["b", { mode: "new", title: "ok", summary: "y".repeat(2001) }],
    ]);

    expect(commitProblems(groups, long, new Set([1, 2]))).toEqual([
      'Tên concept "Concept a" dài quá 200 ký tự.',
      'Tóm tắt concept "Concept b" dài quá 2000 ký tự.',
    ]);
  });

  it("asks to pick a concept when 'existing' has no selection yet", () => {
    const pending = new Map<string, ConceptChoice>([["a", { mode: "existing", id: null }]]);

    expect(commitProblems(groups, pending, new Set([1]))).toEqual([
      'Chọn concept có sẵn cho "Concept a".',
    ]);
  });
});

describe("defaultChoice", () => {
  it("starts as a new concept named after the draft", () => {
    expect(defaultChoice(groupByConcept(list)[0]!)).toEqual({
      mode: "new",
      title: "Concept a",
      summary: "Tóm tắt a",
    });
  });
});

describe("candidateTitle", () => {
  it.each([
    [{ format: "flashcard", content: { front: "Mặt trước" } }, "Mặt trước"],
    [{ format: "vocab", content: { word: "interest", part_of_speech: "noun" } }, "interest (noun)"],
    [{ format: "mcq", content: { prompt: "Hỏi?" } }, "Hỏi?"],
    [{ format: "true_false", content: { prompt: "Đúng?" } }, "Đúng?"],
    [{ format: "short_answer", content: { prompt: "Giải thích" } }, "Giải thích"],
    [{ format: "scenario", content: { situation: "Bạn có 10 triệu", prompt: "Làm gì?" } }, "Bạn có 10 triệu"],
  ])("titles %j", (partial, title) => {
    expect(candidateTitle(partial as Pick<Candidate, "format" | "content">)).toBe(title);
  });

  it("is empty for a malformed content instead of throwing", () => {
    expect(candidateTitle({ format: "mcq", content: {} })).toBe("");
  });
});

describe("similarCandidateId", () => {
  it("reads the candidate a 422 similar-question error is about", () => {
    expect(similarCandidateId({ message: "x", candidate_id: 9, matches: [{}] })).toBe(9);
  });

  it("ignores other 422 bodies", () => {
    expect(similarCandidateId("Invalid")).toBeNull();
    expect(similarCandidateId({ message: "Invalid content", errors: [] })).toBeNull();
    expect(similarCandidateId({ candidate_id: "9", matches: [] })).toBeNull();
    expect(similarCandidateId(null)).toBeNull();
  });
});
