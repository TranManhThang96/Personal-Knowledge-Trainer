import type { ConceptInsight } from "../../api/types";
import { conceptSummary, masteryLabel, masteryPercent } from "../../lib/concepts";
import { Badge } from "../ui/badge";
import { ProgressBar } from "../ui/progress";

export function ConceptList({ concepts }: { concepts: readonly ConceptInsight[] }) {
  if (concepts.length === 0) return null;
  return (
    <details className="group mt-1">
      <summary className="min-h-11 cursor-pointer list-none py-2 text-sm text-accent">
        {conceptSummary(concepts)}
      </summary>
      <ul className="grid gap-3 pb-1">
        {concepts.map((concept) => (
          <li
            key={concept.concept_id}
            data-testid={`concept-${concept.concept_id}`}
            className="grid gap-1"
          >
            <div className="flex items-center justify-between gap-2 text-sm">
              <span className="truncate font-medium">{concept.title}</span>
              {concept.has_blind_spot ? <Badge tone="warn">Điểm mù</Badge> : null}
            </div>
            <ProgressBar
              value={masteryPercent(concept.mastery)}
              label={`${concept.title}: ${masteryLabel(concept.mastery)}`}
            />
            <span className="text-xs text-muted">{masteryLabel(concept.mastery)}</span>
          </li>
        ))}
      </ul>
    </details>
  );
}
