import type { DayPlan } from "../../api/types";
import { budgetText, pausedNotice, planHeadline } from "../../lib/plan";
import { Card, LinkButton, Switch } from "../ui";

interface Props {
  plan: DayPlan;
  busy: boolean;
  onBusyChange: (busy: boolean) => void;
}

export function PlanCard({ plan, busy, onBusyChange }: Props) {
  const notice = pausedNotice(plan);
  return (
    <Card className="grid gap-3">
      <div data-testid="plan-card" className="grid gap-3">
        <div className="flex items-start justify-between gap-3">
          <div className="grid gap-0.5">
            <p className="text-sm font-medium text-muted">Kế hoạch hôm nay</p>
            <p className="font-display text-xl font-semibold">{planHeadline(plan)}</p>
            <p className="text-xs text-muted">{budgetText(plan)}</p>
          </div>
          <label className="flex min-h-11 shrink-0 items-center gap-2 text-sm">
            <Switch checked={busy} onChange={onBusyChange} label="Hôm nay bận" />
            <span aria-hidden>Hôm nay bận</span>
          </label>
        </div>
        {notice ? <p className="text-sm text-muted">{notice}</p> : null}
        <LinkButton to={busy ? "/study?mode=busy" : "/study"}>
          {plan.count > 0 ? "Bắt đầu ôn" : "Ôn thêm"}
        </LinkButton>
      </div>
    </Card>
  );
}
