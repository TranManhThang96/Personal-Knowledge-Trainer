import { useQuery } from "@tanstack/react-query";
import { api } from "../../api/client";
import type { ConceptChoice, ConceptGroup } from "../../lib/candidates";
import { Input, Select, Textarea } from "../ui/field";

interface ConceptOption {
  id: number;
  title: string;
}

/** Name the concept a group of candidates will join: a new one or one already in the topic. */
export function ConceptPicker({
  topicId,
  group,
  choice,
  onChange,
}: {
  topicId: number;
  group: ConceptGroup;
  choice: ConceptChoice;
  onChange: (choice: ConceptChoice) => void;
}) {
  const options = useQuery({
    queryKey: ["admin", "concepts", "options", topicId],
    queryFn: () => api.get<ConceptOption[]>("/api/admin/concepts", { topic_id: topicId }),
  });

  return (
    <fieldset className="grid gap-2 rounded-md border border-line p-3">
      <legend className="px-1 text-[13px] font-medium">Concept: {group.title}</legend>
      <div className="flex gap-4 text-[13px]" role="radiogroup" aria-label="Chọn concept">
        <label className="flex items-center gap-1">
          <input
            type="radio"
            name={`concept-mode-${group.key}`}
            checked={choice.mode === "new"}
            onChange={() => onChange({ mode: "new", title: group.title, summary: group.summary })}
          />
          Tạo concept mới
        </label>
        <label className="flex items-center gap-1">
          <input
            type="radio"
            name={`concept-mode-${group.key}`}
            checked={choice.mode === "existing"}
            onChange={() => onChange({ mode: "existing", id: null })}
          />
          Dùng concept có sẵn
        </label>
      </div>
      {choice.mode === "new" ? (
        <>
          <label className="grid gap-1 text-[13px]">
            <span className="font-medium">Tên concept</span>
            <Input
              value={choice.title}
              invalid={choice.title.trim() === ""}
              onChange={(event) => onChange({ ...choice, title: event.target.value })}
            />
          </label>
          <label className="grid gap-1 text-[13px]">
            <span className="font-medium">Tóm tắt</span>
            <Textarea
              value={choice.summary}
              onChange={(event) => onChange({ ...choice, summary: event.target.value })}
            />
          </label>
        </>
      ) : (
        <label className="grid gap-1 text-[13px]">
          <span className="font-medium">Concept trong chủ đề</span>
          <Select
            value={choice.id ?? ""}
            onChange={(event) =>
              onChange({ mode: "existing", id: event.target.value === "" ? null : Number(event.target.value) })
            }
          >
            <option value="">Chọn concept</option>
            {options.data?.map((option) => (
              <option key={option.id} value={option.id}>
                {option.title}
              </option>
            ))}
          </Select>
        </label>
      )}
    </fieldset>
  );
}
