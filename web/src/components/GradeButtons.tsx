import { useEffect, useRef } from "react";
import type { Grade } from "../api/types";
import { GRADE_OPTIONS, gradeForKey } from "../lib/grades";

interface Props {
  onGrade: (grade: Grade) => void;
  disabled?: boolean;
  /** Mức AI gợi ý: được chọn sẵn (focus) nhưng người học vẫn là người bấm chốt. */
  suggested?: Grade | null;
}

export function GradeButtons({ onGrade, disabled = false, suggested = null }: Props) {
  const suggestedButton = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (disabled) return;
    const handler = (event: KeyboardEvent) => {
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      const target = event.target;
      if (
        target instanceof HTMLElement &&
        /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName)
      )
        return;
      const grade = gradeForKey(event.key);
      if (grade) onGrade(grade);
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [onGrade, disabled]);

  useEffect(() => {
    if (!disabled && suggested) suggestedButton.current?.focus();
  }, [disabled, suggested]);

  return (
    <div role="group" aria-label="Chấm mức nhớ" className="grid grid-cols-4 gap-2">
      {GRADE_OPTIONS.map((option) => {
        const isSuggested = suggested === option.grade;
        return (
          <button
            key={option.grade}
            ref={isSuggested ? suggestedButton : undefined}
            type="button"
            disabled={disabled}
            onClick={() => onGrade(option.grade)}
            aria-keyshortcuts={option.key}
            className={`min-h-16 rounded-2xl px-1 text-lg font-semibold disabled:opacity-50 ${option.tone} ${
              isSuggested ? "ring-4 ring-accent ring-offset-2 ring-offset-bg" : ""
            }`}
          >
            {option.label}
            {isSuggested ? <span className="sr-only"> AI gợi ý</span> : null}
            <span aria-hidden="true" className="block text-xs font-normal opacity-80">
              {option.key}
              {isSuggested ? " · AI gợi ý" : ""}
            </span>
          </button>
        );
      })}
    </div>
  );
}
