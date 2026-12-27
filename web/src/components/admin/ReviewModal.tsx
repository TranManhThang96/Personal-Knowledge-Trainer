import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { adminApi } from "../../api/endpoints";
import { ApiError, messageFor } from "../../api/errors";
import type { Candidate, Job } from "../../api/types";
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
} from "../../lib/candidates";
import { FORMAT_LABELS, type GroupFormat } from "../../lib/jobGroups";
import { Badge } from "../ui/badge";
import { Button } from "../ui/button";
import { Modal } from "../ui/Modal";
import { useToast } from "../ui/Toast";
import { useConfirm } from "../ui/Confirm";
import { CandidateEditor } from "./CandidateEditor";
import { ConceptPicker } from "./ConceptPicker";
import { EmptyState } from "./EmptyState";
import { QuestionDrawer } from "./QuestionDrawer";

export function ReviewModal({
  job,
  open,
  onClose,
}: {
  job: Job | null;
  open: boolean;
  onClose: () => void;
}) {
  const client = useQueryClient();
  const toast = useToast();
  const confirm = useConfirm();
  const jobId = job?.id ?? 0;
  const query = useQuery({
    queryKey: ["admin", "candidates", jobId],
    queryFn: () => adminApi.candidates(jobId),
    enabled: open && job !== null,
  });
  const [publish, setPublish] = useState(false);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [forced, setForced] = useState<Set<number>>(new Set());
  const [activeId, setActiveId] = useState<number | null>(null);
  const [discarding, setDiscarding] = useState(false);
  const [drafts, setDrafts] = useState<Map<number, CandidateDraft>>(new Map());
  const [choices, setChoices] = useState<Map<string, ConceptChoice>>(new Map());
  const [viewQuestionId, setViewQuestionId] = useState<number | null>(null);
  const seededForJob = useRef<number | null>(null);

  const candidates = useMemo(() => query.data ?? [], [query.data]);
  const groups = useMemo(() => groupByConcept(candidates), [candidates]);
  const active = candidates.find((candidate) => candidate.id === activeId) ?? candidates[0] ?? null;
  const activeGroup = groups.find((group) => group.candidates.some((c) => c.id === active?.id)) ?? null;
  const problems = commitProblems(groups, choices, selected);

  useEffect(() => {
    // Seed once per job. Editing a candidate replaces query data and must not wipe
    // the boxes the admin already ticked or the concept names already typed; switching
    // to another job must reseed so no selection leaks across jobs.
    if (!open) {
      seededForJob.current = null;
      return;
    }
    if (!query.data || seededForJob.current === jobId) return;
    seededForJob.current = jobId;
    const seeded = groupByConcept(query.data);
    setSelected(initialSelection(query.data));
    setActiveId(query.data.find((candidate) => !candidate.blocking)?.id ?? query.data[0]?.id ?? null);
    setPublish(false);
    setForced(new Set());
    setDrafts(new Map());
    setChoices(new Map(seeded.map((group) => [group.key, defaultChoice(group)])));
  }, [open, jobId, query.data]);

  const rememberDraft = useCallback((id: number, draft: CandidateDraft) => {
    setDrafts((current) => new Map(current).set(id, draft));
  }, []);

  const commit = useMutation({
    mutationFn: (forcedIds: ReadonlySet<number>) =>
      adminApi.commitJob(jobId, {
        publish,
        concepts: buildCommitConcepts(groups, choices, selected, forcedIds, drafts),
      }),
    onSuccess: (result) => {
      const parts = [`Đã lưu ${result.saved} câu`];
      if (result.concepts_created > 0) parts.push(`${result.concepts_created} concept mới`);
      if (result.skipped.length > 0) parts.push(`bỏ ${result.skipped.length} câu trùng`);
      toast.show(parts.join(", "), result.skipped.length > 0 ? "warn" : "ok");
      void client.invalidateQueries({ queryKey: ["admin"] });
      onClose();
    },
    onError: (error) => {
      const id = error instanceof ApiError && error.status === 422 ? similarCandidateId(error.detail) : null;
      if (id !== null) {
        setForced((current) => new Set(current).add(id));
        setActiveId(id);
        toast.show("Có câu tương tự câu đã có. Xem lại rồi bấm Lưu lần nữa để giữ.", "warn");
        return;
      }
      toast.show(messageFor(error), "danger");
    },
  });

  const discard = async () => {
    if (!active) return;
    const ok = await confirm({
      title: `Bỏ bản nháp #${active.id}?`,
      body: candidateTitle(active),
      confirmLabel: "Bỏ câu",
      tone: "danger",
    });
    if (!ok) return;
    setDiscarding(true);
    try {
      await adminApi.discardCandidate(jobId, active.id);
      setSelected((current) => {
        const next = new Set(current);
        next.delete(active.id);
        return next;
      });
      toast.show("Đã bỏ bản nháp", "muted");
      await client.invalidateQueries({ queryKey: ["admin", "candidates", jobId] });
    } catch (error) {
      toast.show(messageFor(error), "danger");
    } finally {
      setDiscarding(false);
    }
  };

  const toggle = (candidate: Candidate, checked: boolean) => {
    setSelected((current) => {
      const next = new Set(current);
      if (checked) next.add(candidate.id);
      else next.delete(candidate.id);
      return next;
    });
  };

  const shown = (key: string, fallback: string) => {
    const choice = choices.get(key);
    return choice?.mode === "new" && choice.title.trim() !== "" ? choice.title : fallback;
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      size="lg"
      title={`Duyệt job #${jobId}`}
      footer={
        <>
          <label className="mr-auto flex items-center gap-2 text-[13px]">
            <input type="checkbox" checked={publish} onChange={(event) => setPublish(event.target.checked)} />
            Xuất bản ngay
          </label>
          <Button size="sm" variant="secondary" onClick={onClose}>
            Đóng
          </Button>
          <Button
            size="sm"
            disabled={selected.size === 0 || commit.isPending || candidates.length === 0 || problems.length > 0}
            loading={commit.isPending}
            onClick={() => commit.mutate(forced)}
          >
            Lưu {selected.size} câu
          </Button>
        </>
      }
    >
      {query.isPending ? <p role="status" className="p-6 text-center text-muted">Đang tải bản nháp…</p> : null}
      {query.error ? <p role="alert" className="text-danger">{messageFor(query.error)}</p> : null}
      {query.data && candidates.length === 0 ? (
        <EmptyState title="Không còn câu nào" body="Tất cả candidate đã được xử lý." />
      ) : null}
      <div className="grid h-[70vh] grid-cols-[400px_1fr] gap-4">
        <div className="grid min-h-0 grid-rows-[auto_1fr] gap-2 border-r border-line pr-2">
          <div className="flex flex-wrap gap-1">
            <Button size="sm" variant="secondary" onClick={() => setSelected(selectAll(candidates))}>
              Chọn tất cả
            </Button>
            <Button size="sm" variant="secondary" onClick={() => setSelected(new Set())}>
              Bỏ chọn tất cả
            </Button>
            <Button size="sm" variant="secondary" onClick={() => setSelected(excludeBlocking(selected, candidates))}>
              Bỏ câu trùng
            </Button>
          </div>
          <div className="overflow-auto">
            {groups.map((group) => {
              const state = groupState(group, selected);
              return (
                <section key={group.key} aria-label={`Concept ${group.title}`} className="mb-3">
                  <header className="flex items-center gap-2 border-b border-line bg-surface-2 p-2">
                    <input
                      type="checkbox"
                      aria-label={`Chọn cả concept ${group.title}`}
                      checked={state === "all"}
                      ref={(element) => {
                        if (element) element.indeterminate = state === "some";
                      }}
                      onChange={(event) => setSelected(setGroupSelected(selected, group, event.target.checked))}
                      className="h-4 w-4"
                    />
                    <button
                      type="button"
                      className="min-w-0 flex-1 truncate text-left text-[13px] font-semibold"
                      onClick={() => setActiveId(group.candidates[0]?.id ?? null)}
                    >
                      {shown(group.key, group.title)}
                    </button>
                    <span className="text-[12px] text-muted">{group.candidates.length} câu</span>
                  </header>
                  <ol>
                    {group.candidates.map((candidate) => {
                      const similar = candidate.similar?.[0];
                      return (
                        <li
                          key={candidate.id}
                          className={`flex items-start gap-2 border-b border-line p-2 pl-6 ${active?.id === candidate.id ? "bg-accent-soft" : ""}`}
                        >
                          <input
                            type="checkbox"
                            aria-label={`Chọn câu ${candidate.id}`}
                            checked={selected.has(candidate.id)}
                            disabled={candidate.status !== "pending"}
                            onChange={(event) => toggle(candidate, event.target.checked)}
                            className="mt-1 h-4 w-4"
                          />
                          <button type="button" className="min-w-0 flex-1 text-left" onClick={() => setActiveId(candidate.id)}>
                            <span className="flex flex-wrap items-center gap-1 text-[12px] text-muted">
                              #{candidate.id}
                              <Badge tone="muted">{FORMAT_LABELS[candidate.format as GroupFormat] ?? candidate.format}</Badge>
                              <Badge tone="muted">L{candidate.mastery_level}</Badge>
                              <Badge tone="muted">{candidate.level}</Badge>
                              {candidate.status === "saved" ? <Badge tone="ok">Đã lưu</Badge> : null}
                              {candidate.blocking ? (
                                <Badge tone="danger">Trùng câu đã có</Badge>
                              ) : similar ? (
                                <Badge tone="warn">Giống {Math.round(similar.similarity * 100)}%</Badge>
                              ) : null}
                            </span>
                            <span className="block truncate">{candidateTitle(candidate)}</span>
                          </button>
                        </li>
                      );
                    })}
                  </ol>
                </section>
              );
            })}
          </div>
        </div>
        <div className="grid content-start gap-3 overflow-auto" aria-busy={discarding}>
          {activeGroup && job ? (
            <ConceptPicker
              topicId={job.topic_id}
              group={activeGroup}
              choice={choices.get(activeGroup.key) ?? defaultChoice(activeGroup)}
              onChange={(choice) => setChoices((current) => new Map(current).set(activeGroup.key, choice))}
            />
          ) : null}
          {active && job ? (
            <CandidateEditor
              jobId={job.id}
              topicId={job.topic_id}
              candidate={active}
              draft={drafts.get(active.id)}
              onDraft={(draft) => rememberDraft(active.id, draft)}
              onOpenQuestion={setViewQuestionId}
              onDiscard={() => void discard()}
              onSaved={(next) => {
                client.setQueryData(["admin", "candidates", jobId], (old: Candidate[] | undefined) =>
                  old?.map((candidate) => (candidate.id === next.id ? next : candidate)) ?? old,
                );
              }}
            />
          ) : null}
        </div>
      </div>
      {problems.length > 0 ? (
        <ul role="alert" className="mt-2 list-disc pl-5 text-[12px] text-danger">
          {problems.map((problem) => (
            <li key={problem}>{problem}</li>
          ))}
        </ul>
      ) : null}
      {commit.error && similarCandidateId((commit.error as ApiError).detail) === null ? (
        <p role="alert" className="mt-2 text-[12px] text-danger">{messageFor(commit.error)}</p>
      ) : null}
      <QuestionDrawer
        questionId={viewQuestionId}
        onClose={() => setViewQuestionId(null)}
        onOpenQuestion={setViewQuestionId}
      />
    </Modal>
  );
}
