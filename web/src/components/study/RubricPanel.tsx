import type { StudyEvaluation } from "../../api/types";
import { gradeLabel } from "../../lib/grades";
import { criterionLabel, formatScore } from "../../lib/rubric";

/**
 * Bảng rubric AI: tiêu chí + điểm + lý do, tổng điểm, mức gợi ý, nhận xét.
 * Chỉ trình bày; người học vẫn chọn grade ở GradeButtons bên dưới.
 */
export function RubricPanel({ evaluation }: { evaluation: StudyEvaluation }) {
  const { criteria, total_score, suggested_grade, feedback } = evaluation;
  return (
    <section
      aria-label="AI chấm bài"
      className="grid gap-3 rounded-card border border-line bg-surface p-4"
    >
      <div className="flex items-baseline justify-between gap-2">
        <h2 className="font-display text-lg font-semibold">Gợi ý từ AI</h2>
        <p className="text-right text-sm text-muted">
          Tổng{" "}
          <strong className="font-display text-2xl text-fg">
            {formatScore(total_score, 10)}
          </strong>
          {suggested_grade ? (
            <span className="block">Gợi ý: {gradeLabel(suggested_grade)}</span>
          ) : null}
        </p>
      </div>
      <table className="w-full text-left text-sm">
        <caption className="sr-only">Điểm từng tiêu chí</caption>
        <thead>
          <tr className="text-xs text-muted">
            <th scope="col" className="py-1 font-medium">
              Tiêu chí
            </th>
            <th scope="col" className="py-1 text-right font-medium">
              Điểm
            </th>
          </tr>
        </thead>
        <tbody>
          {criteria.map((criterion) => (
            <tr key={criterion.name} className="border-t border-line align-top">
              <th scope="row" className="py-2 pr-2 font-medium">
                {criterionLabel(criterion.name)}
                <span className="block text-xs font-normal text-muted">
                  {criterion.rationale}
                </span>
              </th>
              <td className="py-2 text-right tabular-nums">
                {formatScore(criterion.score, criterion.max)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="rounded-xl bg-surface-2 p-3 text-sm">{feedback}</p>
      <p className="text-xs text-muted">
        AI chỉ gợi ý — bạn chọn mức cuối cùng bên dưới.
      </p>
    </section>
  );
}
