import { LEVELS, type Level } from "./levels";
import { parseWhole } from "./numbers";

export const FORMATS = ["flashcard", "vocab", "mcq", "true_false", "short_answer", "scenario"] as const;
export type GroupFormat = (typeof FORMATS)[number];

export const FORMAT_LABELS: Record<GroupFormat, string> = {
  flashcard: "Flashcard",
  vocab: "Từ vựng",
  mcq: "Trắc nghiệm",
  true_false: "Đúng / Sai",
  short_answer: "Trả lời ngắn",
  scenario: "Tình huống",
};

export const MASTERY_LEVELS = [1, 2, 3, 4] as const;
export type Mastery = (typeof MASTERY_LEVELS)[number];

export const MASTERY_LABELS: Record<Mastery, string> = {
  1: "1 · Nhận diện",
  2: "2 · Nhớ lại",
  3: "3 · Hiểu bản chất",
  4: "4 · Vận dụng",
};

// Same limits as backend/app/generation.py (GenerationGroup, JobParams).
export const MAX_GROUP_COUNT = 50;
export const MAX_JOB_QUESTIONS = 50;

/** One editable table row; `count` stays text so a half-typed number is not lost. */
export interface GroupRow {
  key: number;
  format: GroupFormat;
  mastery: Mastery;
  level: Level;
  count: string;
}

export interface GroupPayload {
  format: GroupFormat;
  mastery_level: Mastery;
  level: Level;
  count: number;
}

/** "Bộ đầy đủ" (spec 9.1): the default of Paste & Generate and the JobForm preset button. */
export const FULL_SET_PRESET: readonly GroupPayload[] = [
  { format: "flashcard", mastery_level: 1, level: "easy", count: 5 },
  { format: "mcq", mastery_level: 2, level: "medium", count: 5 },
  { format: "short_answer", mastery_level: 3, level: "medium", count: 3 },
  { format: "scenario", mastery_level: 4, level: "hard", count: 2 },
];

export function presetRows(): GroupRow[] {
  return FULL_SET_PRESET.map((group, index) => ({
    key: index + 1,
    format: group.format,
    mastery: group.mastery_level,
    level: group.level,
    count: String(group.count),
  }));
}

export function newRow(key: number): GroupRow {
  return { key, format: "mcq", mastery: 2, level: "medium", count: "5" };
}

export interface GroupsCheck {
  payload: GroupPayload[];
  total: number;
  rowErrors: Record<number, string>;
  error: string | null;
  ok: boolean;
}

export function validateGroups(rows: readonly GroupRow[], maxTotal: number = MAX_JOB_QUESTIONS): GroupsCheck {
  const payload: GroupPayload[] = [];
  const rowErrors: Record<number, string> = {};
  const seen = new Set<string>();
  let total = 0;
  for (const row of rows) {
    const count = parseWhole(row.count);
    if (count === null || count < 1 || count > MAX_GROUP_COUNT) {
      rowErrors[row.key] = `Số câu phải là số nguyên 1..${MAX_GROUP_COUNT}.`;
      continue;
    }
    total += count;
    const triple = `${row.format}|${row.mastery}|${row.level}`;
    if (seen.has(triple)) {
      rowErrors[row.key] = "Trùng (dạng, mức, độ khó) với một dòng phía trên.";
      continue;
    }
    seen.add(triple);
    payload.push({ format: row.format, mastery_level: row.mastery, level: row.level, count });
  }
  let error: string | null = null;
  if (rows.length === 0) error = "Cần ít nhất một nhóm.";
  else if (total > maxTotal) error = `Tổng ${total} câu vượt giới hạn ${maxTotal} mỗi job.`;
  return { payload, total, rowErrors, error, ok: error === null && Object.keys(rowErrors).length === 0 };
}

export { LEVELS };
