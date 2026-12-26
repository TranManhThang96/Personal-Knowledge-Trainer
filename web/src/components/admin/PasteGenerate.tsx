import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { adminApi, qk } from "../../api/endpoints";
import type { Job } from "../../api/types";
import { jobRefetchInterval } from "../../lib/jobs";
import { canGenerate, pasteOutcome, presetGroups, readLastTopic, rememberTopic } from "../../lib/pasteGenerate";
import { Button } from "../ui/button";
import { Select, Textarea } from "../ui/field";
import { ErrorNote } from "../ui";
import { useToast } from "../ui/Toast";

function storage(): Storage | null {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

/** Paste text, pick a topic, get the full-set job (spec 9.1) and land in the review. */
export function PasteGenerate({ onReview }: { onReview: (job: Job) => void }) {
  const client = useQueryClient();
  const toast = useToast();
  const topics = useQuery({ queryKey: qk.admin.topics, queryFn: adminApi.topics });
  const [text, setText] = useState("");
  const [topicId, setTopicId] = useState("");
  const [jobId, setJobId] = useState<number | null>(null);
  const handled = useRef<number | null>(null);

  useEffect(() => {
    // Restore once, after topics load, and never override a choice already made.
    if (topics.data && topicId === "") {
      setTopicId(readLastTopic(storage(), topics.data.map((topic) => topic.id)));
    }
  }, [topics.data, topicId]);

  const start = useMutation({
    mutationFn: async () => {
      const source = await adminApi.sourceFromText(text);
      return adminApi.createJob({
        source_id: source.id,
        topic_id: Number(topicId),
        params: { groups: presetGroups() },
      });
    },
    onSuccess: (job) => {
      rememberTopic(storage(), Number(topicId));
      handled.current = null;
      setJobId(job.id);
      setText("");
      void client.invalidateQueries({ queryKey: qk.admin.sources });
      void client.invalidateQueries({ queryKey: qk.admin.jobs });
    },
  });

  const job = useQuery({
    queryKey: ["admin", "job", jobId],
    queryFn: () => adminApi.job(jobId as number),
    enabled: jobId !== null,
    refetchInterval: (query) => jobRefetchInterval(query.state.data),
    staleTime: 0,
  });

  const outcome = job.data ? pasteOutcome(job.data) : null;

  useEffect(() => {
    if (!job.data || !outcome || outcome.kind === "waiting" || handled.current === job.data.id) return;
    handled.current = job.data.id;
    void client.invalidateQueries({ queryKey: qk.admin.jobs });
    if (outcome.kind === "review") onReview(job.data);
    else if (outcome.kind === "empty") toast.show("Job xong nhưng không có câu nào để duyệt", "warn");
    else toast.show(`Job lỗi: ${outcome.message}`, "danger");
  }, [job.data, outcome, client, onReview, toast]);

  const waiting = jobId !== null && (outcome === null || outcome.kind === "waiting");
  const busy = start.isPending || waiting;

  return (
    <section className="grid gap-3 rounded-lg border border-line bg-surface p-4" aria-label="Paste & Generate">
      <div>
        <h2 className="text-sm font-semibold">Paste &amp; Generate</h2>
        <p className="text-[12px] text-muted">
          Dán văn bản, chọn chủ đề: sinh bộ đầy đủ (5 flashcard, 5 trắc nghiệm, 3 trả lời ngắn, 2 tình huống) rồi mở
          màn duyệt.
        </p>
      </div>
      <Textarea
        aria-label="Văn bản dán"
        className="min-h-28"
        value={text}
        onChange={(event) => setText(event.target.value)}
        placeholder="Dán đoạn văn bản cần học…"
      />
      <div className="flex flex-wrap items-end gap-2">
        <label className="grid gap-1 text-[13px]">
          <span className="font-medium">Chủ đề của văn bản dán</span>
          <Select value={topicId} onChange={(event) => setTopicId(event.target.value)}>
            <option value="">Chọn chủ đề</option>
            {topics.data?.map((topic) => (
              <option key={topic.id} value={topic.id}>
                {topic.name}
              </option>
            ))}
          </Select>
        </label>
        <Button size="sm" disabled={!canGenerate({ text, topicId, busy })} loading={busy} onClick={() => start.mutate()}>
          Dán &amp; sinh
        </Button>
        {waiting ? (
          <span role="status" className="text-[12px] text-muted">
            Đang sinh job #{jobId}…
          </span>
        ) : null}
      </div>
      <ErrorNote error={start.error ?? job.error} />
    </section>
  );
}
