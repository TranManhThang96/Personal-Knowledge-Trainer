import { useState } from "react";
import type { StudyCardProps } from "../StudyCard";
import { GradeButtons } from "../GradeButtons";
import { Button } from "../ui";
import { answerError, MAX_ANSWER_CHARS, suggestedGrade } from "../../lib/rubric";
import { RubricPanel } from "./RubricPanel";
import { text } from "./content";

/**
 * short_answer / scenario: submit free text, show rubric + reference answer + key
 * points, then the learner confirms one of four grades (AI suggests one).
 */
export function OpenAnswerCard({
  card,
  busy,
  confidence,
  result,
  onSubmitText,
  onConfirm,
}: StudyCardProps) {
  const [answer, setAnswer] = useState("");
  const content = card.content;
  const isScenario = card.format === "scenario";
  const problem = answerError(answer);
  const ready = confidence !== null && !busy && problem === null;

  return (
    <div className="grid gap-4">
      <div className="rounded-card border border-line bg-surface p-5">
        <span className="text-sm text-muted">
          {card.topic_name} · {card.concept_title} · {card.level}
          {card.is_new ? " · mới" : ""}
        </span>
        {isScenario ? (
          <p className="mt-3 text-muted">{text(content, "situation")}</p>
        ) : null}
        <p id="question-prompt" data-testid="card-front" className="mt-3 font-display text-2xl font-semibold">
          {text(content, "prompt")}
        </p>
      </div>

      {result === null ? (
        <div className="grid gap-2">
          <label className="grid gap-1 text-[13px]">
            <span className="font-medium">Câu trả lời của bạn</span>
            <textarea
              aria-label="Câu trả lời của bạn"
              value={answer}
              maxLength={MAX_ANSWER_CHARS}
              disabled={busy || confidence === null}
              readOnly={busy}
              onChange={(event) => setAnswer(event.target.value)}
              className="min-h-40 w-full rounded-md border border-line bg-surface p-3 text-[14px]"
              placeholder="Viết câu trả lời trước khi xem đáp án…"
            />
          </label>
          <p className="text-right text-xs text-muted">
            {answer.trim().length}/{MAX_ANSWER_CHARS}
          </p>
          {answer.length > 0 && problem ? (
            <p role="alert" className="text-sm text-danger">
              {problem}
            </p>
          ) : null}
          <div className="flex items-center gap-2">
            <Button
              disabled={!ready}
              loading={busy}
              onClick={() => {
                if (busy || confidence === null || problem !== null) return;
                onSubmitText(answer.trim());
              }}
            >
              {busy ? "Đang chấm…" : "Gửi câu trả lời"}
            </Button>
            <span className="text-xs text-muted">1–5000 ký tự</span>
          </div>
          {busy ? (
            <p role="status" className="text-sm text-muted">
              AI đang chấm câu trả lời — thường vài giây, quá 20 giây sẽ chuyển
              sang tự chấm.
            </p>
          ) : null}
        </div>
      ) : (
        <div className="grid gap-4">
          {result.evaluation ? (
            <RubricPanel evaluation={result.evaluation} />
          ) : (
            <p className="rounded-xl border border-line bg-surface-2 p-3 text-sm text-muted">
              AI chưa chấm được câu này. So với đáp án tham chiếu bên dưới rồi tự
              chọn mức phù hợp.
            </p>
          )}
          <section
            role="region"
            aria-label="Đáp án tham chiếu"
            className="rounded-card border border-line bg-accent-soft p-4"
          >
            <p className="text-sm font-semibold">Đáp án tham chiếu</p>
            <p className="mt-1">{result.reference_answer}</p>
            {result.key_points && result.key_points.length > 0 ? (
              <>
                <p className="mt-3 text-sm font-semibold">Ý chính</p>
                <ul className="mt-1 list-disc pl-5">
                  {result.key_points.map((point) => <li key={point}>{point}</li>)}
                </ul>
              </>
            ) : null}
            {result.tradeoffs && result.tradeoffs.length > 0 ? (
              <>
                <p className="mt-3 text-sm font-semibold">Đánh đổi</p>
                <ul className="mt-1 list-disc pl-5">
                  {result.tradeoffs.map((point) => <li key={point}>{point}</li>)}
                </ul>
              </>
            ) : null}
          </section>

          <div className="grid gap-2">
            <p className="text-sm text-muted">Bạn tự chấm câu trả lời này:</p>
            <GradeButtons
              disabled={busy || !result.needs_self_grade}
              onGrade={(grade) => onConfirm(grade)}
              suggested={suggestedGrade(result.evaluation)}
            />
          </div>
        </div>
      )}
    </div>
  );
}
