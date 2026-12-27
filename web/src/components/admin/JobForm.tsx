import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { adminApi, qk } from "../../api/endpoints";
import {
  FORMATS,
  FORMAT_LABELS,
  LEVELS,
  MASTERY_LABELS,
  MASTERY_LEVELS,
  MAX_JOB_QUESTIONS,
  newRow,
  presetRows,
  validateGroups,
  type GroupFormat,
  type GroupRow,
  type Mastery,
} from "../../lib/jobGroups";
import type { Level } from "../../lib/levels";
import { Button } from "../ui/button";
import { Input, Select } from "../ui/field";
import { ErrorNote } from "../ui";
import { useToast } from "../ui/Toast";

export function JobForm({
  source,
  onCreated,
}: {
  source: { id: number; chars: number; preview?: string };
  onCreated: (jobId: number) => void;
}) {
  const client = useQueryClient();
  const toast = useToast();
  const topics = useQuery({ queryKey: qk.admin.topics, queryFn: adminApi.topics });
  const [topicId, setTopicId] = useState("");
  const nextKey = useRef(2);
  const [rows, setRows] = useState<GroupRow[]>([newRow(1)]);
  const check = validateGroups(rows);

  const patch = (key: number, change: Partial<GroupRow>) =>
    setRows((current) => current.map((row) => (row.key === key ? { ...row, ...change } : row)));

  const applyPreset = () => {
    const preset = presetRows();
    nextKey.current = preset.length + 1;
    setRows(preset);
  };

  const create = useMutation({
    mutationFn: () =>
      adminApi.createJob({
        source_id: source.id,
        topic_id: Number(topicId),
        params: { groups: check.payload },
      }),
    onSuccess: (job) => {
      toast.show(`Đã tạo job #${job.id}`);
      void client.invalidateQueries({ queryKey: qk.admin.jobs });
      onCreated(job.id);
    },
  });

  return (
    <section className="grid gap-3 rounded-lg border border-line bg-surface p-4">
      <div>
        <h2 className="text-sm font-semibold">Sinh từ nguồn #{source.id}</h2>
        <p className="text-[12px] text-muted">{source.chars.toLocaleString("vi-VN")} ký tự</p>
      </div>
      {source.preview ? (
        <p className="max-h-32 overflow-auto rounded-md bg-surface-2 p-2 text-[12px] text-muted">{source.preview}</p>
      ) : null}
      <label className="grid gap-1 text-[13px]">
        <span className="font-medium">Chủ đề</span>
        <Select value={topicId} onChange={(event) => setTopicId(event.target.value)}>
          <option value="">Chọn chủ đề</option>
          {topics.data?.map((topic) => (
            <option key={topic.id} value={topic.id}>
              {topic.name}
            </option>
          ))}
        </Select>
      </label>

      <div className="grid gap-2">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[13px] font-medium">Nhóm câu hỏi</span>
          <Button size="sm" variant="secondary" onClick={applyPreset}>
            Bộ đầy đủ
          </Button>
        </div>
        {rows.map((row, index) => (
          <div key={row.key} className="grid gap-1 rounded-md border border-line p-2">
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              <Select
                aria-label={`Dạng câu dòng ${index + 1}`}
                value={row.format}
                onChange={(event) => patch(row.key, { format: event.target.value as GroupFormat })}
              >
                {FORMATS.map((format) => (
                  <option key={format} value={format}>
                    {FORMAT_LABELS[format]}
                  </option>
                ))}
              </Select>
              <Select
                aria-label={`Mức làm chủ dòng ${index + 1}`}
                value={row.mastery}
                onChange={(event) => patch(row.key, { mastery: Number(event.target.value) as Mastery })}
              >
                {MASTERY_LEVELS.map((mastery) => (
                  <option key={mastery} value={mastery}>
                    {MASTERY_LABELS[mastery]}
                  </option>
                ))}
              </Select>
              <Select
                aria-label={`Độ khó dòng ${index + 1}`}
                value={row.level}
                onChange={(event) => patch(row.key, { level: event.target.value as Level })}
              >
                {LEVELS.map((level) => (
                  <option key={level} value={level}>
                    {level}
                  </option>
                ))}
              </Select>
              <div className="flex items-center gap-1">
                <Input
                  aria-label={`Số câu dòng ${index + 1}`}
                  className="h-8 min-h-8 text-[13px]"
                  inputMode="numeric"
                  value={row.count}
                  invalid={Boolean(check.rowErrors[row.key])}
                  onChange={(event) => patch(row.key, { count: event.target.value })}
                />
                <Button
                  size="sm"
                  variant="secondary"
                  aria-label={`Xoá dòng ${index + 1}`}
                  onClick={() => setRows((current) => current.filter((entry) => entry.key !== row.key))}
                >
                  ×
                </Button>
              </div>
            </div>
            {check.rowErrors[row.key] ? (
              <p role="alert" className="text-[12px] text-danger">
                {check.rowErrors[row.key]}
              </p>
            ) : null}
          </div>
        ))}
        <div>
          <Button
            size="sm"
            variant="secondary"
            onClick={() => {
              setRows((current) => [...current, newRow(nextKey.current)]);
              nextKey.current += 1;
            }}
          >
            + Thêm nhóm
          </Button>
        </div>
      </div>

      <p className="text-[12px] text-muted">
        Tổng {check.total} câu (tối đa {MAX_JOB_QUESTIONS} mỗi job). Kết quả vào job chờ duyệt, chưa vào kho câu hỏi.
      </p>
      {check.error ? (
        <p role="alert" className="text-[12px] text-danger">
          {check.error}
        </p>
      ) : null}
      <Button size="sm" disabled={!topicId || !check.ok} loading={create.isPending} onClick={() => create.mutate()}>
        Tạo job
      </Button>
      <ErrorNote error={create.error} />
    </section>
  );
}
