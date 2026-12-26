import type { Candidate, CommitBody } from "../api/types";
import type { Level } from "./levels";

export interface CandidateDraft {
  mastery_level: number;
  level: Level;
  content: Record<string, unknown>;
}

export interface ConceptGroup {
  key: string;
  title: string;
  summary: string;
  candidates: Candidate[];
}

export type ConceptChoice =
  | { mode: "new"; title: string; summary: string }
  | { mode: "existing"; id: number | null };

const MAX_TITLE = 200;
const MAX_SUMMARY = 2000;

/** Candidates of one job grouped by `concept_key`; the first draft title and summary win. */
export function groupByConcept(candidates: readonly Candidate[]): ConceptGroup[] {
  const groups = new Map<string, ConceptGroup>();
  for (const candidate of candidates) {
    const group = groups.get(candidate.concept_key);
    if (group) group.candidates.push(candidate);
    else {
      groups.set(candidate.concept_key, {
        key: candidate.concept_key,
        title: candidate.concept_title,
        summary: candidate.concept_summary,
        candidates: [candidate],
      });
    }
  }
  return [...groups.values()];
}

export function defaultChoice(group: ConceptGroup): ConceptChoice {
  return { mode: "new", title: group.title, summary: group.summary };
}

const pending = (candidate: Candidate) => candidate.status === "pending";

export function initialSelection(candidates: readonly Candidate[]): Set<number> {
  return new Set(candidates.filter((c) => pending(c) && !c.blocking).map((c) => c.id));
}

export function selectAll(candidates: readonly Candidate[]): Set<number> {
  return new Set(candidates.filter(pending).map((c) => c.id));
}

export function excludeBlocking(selected: ReadonlySet<number>, candidates: readonly Candidate[]): Set<number> {
  const blocking = new Set(candidates.filter((c) => c.blocking).map((c) => c.id));
  return new Set([...selected].filter((id) => !blocking.has(id)));
}

export function setGroupSelected(selected: ReadonlySet<number>, group: ConceptGroup, checked: boolean): Set<number> {
  const next = new Set(selected);
  for (const candidate of group.candidates.filter(pending)) {
    if (checked) next.add(candidate.id);
    else next.delete(candidate.id);
  }
  return next;
}

export function groupState(group: ConceptGroup, selected: ReadonlySet<number>): "all" | "some" | "none" {
  const open = group.candidates.filter(pending);
  const chosen = open.filter((c) => selected.has(c.id)).length;
  if (chosen === 0) return "none";
  return chosen === open.length ? "all" : "some";
}

type CommitConcept = CommitBody["concepts"][number];

/**
 * One `concepts[]` entry per group. Every pending candidate is listed with its include
 * flag, so unticked ones are discarded server-side, and an unsaved edit travels in the
 * payload instead of being silently dropped.
 */
export function buildCommitConcepts(
  groups: readonly ConceptGroup[],
  choices: ReadonlyMap<string, ConceptChoice>,
  selected: ReadonlySet<number>,
  forced: ReadonlySet<number>,
  drafts: ReadonlyMap<number, CandidateDraft>,
): CommitConcept[] {
  return groups.map((group) => {
    const choice = choices.get(group.key) ?? defaultChoice(group);
    const concept = (
      choice.mode === "existing" && choice.id !== null
        ? { id: choice.id }
        : {
            title: (choice.mode === "new" ? choice.title.trim() : "") || group.title,
            summary: choice.mode === "new" ? choice.summary.trim() : group.summary,
          }
    ) as CommitConcept["concept"];
    return {
      concept,
      questions: group.candidates.filter(pending).map((candidate) => {
        const draft = drafts.get(candidate.id);
        return {
          candidate_id: candidate.id,
          include: selected.has(candidate.id),
          force: forced.has(candidate.id),
          ...(draft ? { mastery_level: draft.mastery_level, level: draft.level, content: draft.content } : {}),
        } as CommitConcept["questions"][number];
      }),
    };
  });
}

/** Reasons Lưu must stay disabled; only concepts that will really receive questions count. */
export function commitProblems(
  groups: readonly ConceptGroup[],
  choices: ReadonlyMap<string, ConceptChoice>,
  selected: ReadonlySet<number>,
): string[] {
  const problems: string[] = [];
  for (const group of groups) {
    if (!group.candidates.some((c) => pending(c) && selected.has(c.id))) continue;
    const choice = choices.get(group.key) ?? defaultChoice(group);
    if (choice.mode === "existing") {
      if (choice.id === null) problems.push(`Chọn concept có sẵn cho "${group.title}".`);
      continue;
    }
    const title = choice.title.trim();
    if (title === "") problems.push(`Concept "${group.title}" cần có tên.`);
    else if (title.length > MAX_TITLE) problems.push(`Tên concept "${group.title}" dài quá ${MAX_TITLE} ký tự.`);
    if (choice.summary.trim().length > MAX_SUMMARY) {
      problems.push(`Tóm tắt concept "${group.title}" dài quá ${MAX_SUMMARY} ký tự.`);
    }
  }
  return problems;
}

function text(content: Record<string, unknown>, key: string): string {
  const value = content[key];
  return typeof value === "string" ? value : "";
}

/** One-line title of a candidate question, by format. */
export function candidateTitle(candidate: Pick<Candidate, "format" | "content">): string {
  const { format, content } = candidate;
  if (format === "flashcard") return text(content, "front");
  if (format === "vocab") return `${text(content, "word")} (${text(content, "part_of_speech")})`;
  if (format === "scenario") return text(content, "situation");
  return text(content, "prompt");
}

/** Candidate id behind a 422 "similar questions" error, or null for any other 422. */
export function similarCandidateId(detail: unknown): number | null {
  if (typeof detail !== "object" || detail === null) return null;
  const { candidate_id: id, matches } = detail as { candidate_id?: unknown; matches?: unknown };
  return typeof id === "number" && Array.isArray(matches) ? id : null;
}
