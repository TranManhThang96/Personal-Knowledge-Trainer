import type { ConceptInsight } from "../api/types";

/** Mastery levels in use; the spec reserves 5 for presenting/voice. */
export const MAX_MASTERY = 4;

const NAMES: Record<number, string> = {
  1: "Nhận diện",
  2: "Nhớ lại",
  3: "Hiểu bản chất",
  4: "Vận dụng",
};

export function masteryLabel(mastery: number): string {
  if (mastery <= 0) return "Chưa vững mức nào";
  const name = NAMES[mastery];
  return name ? `Mức ${mastery} · ${name}` : `Mức ${mastery}`;
}

export function masteryPercent(mastery: number): number {
  return Math.min(100, Math.max(0, (mastery / MAX_MASTERY) * 100));
}

export function conceptSummary(concepts: readonly ConceptInsight[]): string {
  if (concepts.length === 0) return "Chưa có khái niệm";
  const blind = concepts.filter((concept) => concept.has_blind_spot).length;
  const parts = [`${concepts.length} khái niệm`];
  if (blind > 0) parts.push(`${blind} điểm mù`);
  return parts.join(" · ");
}
