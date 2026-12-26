import { adminApi } from "../../api/endpoints";
import type { AdminQuestion, Candidate } from "../../api/types";
import type { CandidateDraft } from "../../lib/candidates";
import type { Level } from "../../lib/levels";
import type { MasteryLevel } from "../../lib/mastery";
import { QuestionEditor } from "./QuestionEditor";

function asQuestion(candidate: Candidate, topicId: number): AdminQuestion {
  const now = new Date().toISOString();
  return {
    id: candidate.id,
    topic_id: topicId,
    concept_id: 0,
    concept_title: "",
    format: candidate.format,
    mastery_level: candidate.mastery_level,
    level: candidate.level,
    content: candidate.content,
    status: candidate.status,
    content_hash: candidate.content_hash,
    source_id: null,
    created_at: now,
    updated_at: now,
  } as AdminQuestion;
}

/** The step-3 question form, saving to a candidate (PATCH) instead of a question. */
export function CandidateEditor({
  jobId,
  topicId,
  candidate,
  onSaved,
  onDiscard,
  draft,
  onDraft,
  onOpenQuestion,
}: {
  jobId: number;
  topicId: number;
  candidate: Candidate;
  onSaved: (candidate: Candidate) => void;
  onDiscard: () => void;
  draft?: CandidateDraft;
  onDraft?: (draft: CandidateDraft) => void;
  onOpenQuestion?: (questionId: number) => void;
}) {
  return (
    <QuestionEditor
      key={candidate.id}
      question={asQuestion(candidate, topicId)}
      candidateMode
      excludeQuestionId={null}
      savedMessage="Đã lưu bản nháp"
      onDiscard={onDiscard}
      onOpenQuestion={onOpenQuestion}
      initialLevel={draft?.level as Level | undefined}
      initialMastery={draft?.mastery_level as MasteryLevel | undefined}
      initialContent={draft?.content}
      onDraft={
        onDraft
          ? (level, content) =>
              onDraft({
                level,
                mastery_level: draft?.mastery_level ?? candidate.mastery_level,
                content,
              })
          : undefined
      }
      saveOverride={async ({ level, mastery_level, content }) => {
        const next = await adminApi.patchCandidate(jobId, candidate.id, { level, mastery_level, content });
        onDraft?.({
          level: next.level as Level,
          mastery_level: next.mastery_level,
          content: next.content,
        });
        return next as unknown as AdminQuestion;
      }}
      onSaved={(next) => onSaved(next as unknown as Candidate)}
    />
  );
}
