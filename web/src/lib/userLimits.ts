import { parseWhole } from "./numbers";

export type LimitKey = "daily_minutes" | "daily_new_concepts" | "busy_minutes";

/** Same bounds as `UserPatch` in backend/app/admin/users.py. */
export const USER_LIMITS: Record<
  LimitKey,
  { min: number; max: number; label: string; hint: string }
> = {
  daily_minutes: {
    min: 1,
    max: 240,
    label: "Phút ôn mỗi ngày",
    hint: "Số nguyên 1-240; mặc định 15",
  },
  daily_new_concepts: {
    min: 0,
    max: 50,
    label: "Khái niệm mới mỗi ngày",
    hint: "Số nguyên 0-50; mặc định 5",
  },
  busy_minutes: {
    min: 1,
    max: 60,
    label: "Phút ôn ngày bận",
    hint: "Số nguyên 1-60; mặc định 5",
  },
};

export function parseLimit(raw: string, key: LimitKey): number | null {
  const value = parseWhole(raw);
  const { min, max } = USER_LIMITS[key];
  return value !== null && value >= min && value <= max ? value : null;
}
