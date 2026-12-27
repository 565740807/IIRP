import type { Schemas } from "@/lib/api-client";
import { useInsiderN } from "@/lib/windows";
import { useIncludeToday } from "@/lib/viewPrefs";
import { cn } from "@/lib/utils";
import { NPicker } from "@/components/ui/n-picker";
import { TodayChip } from "@/components/analysis/TodayLine";

/**
 * n for insider trade windows: from the link, else the remembered choice, else the default.
 * ``today``: the windows' today block; while a window ends on today's session, the switch
 * between today included (provisional) and completed sessions only sits beside it.
 */
export function NControl({ className, today }: {
  className?: string; today?: Schemas["ProvisionalToday"] | null;
}) {
  const [withToday, setWithToday] = useIncludeToday();
  const choice = useInsiderN();
  if (!today || today.status === "none") return <NPicker {...choice} className={className} />;
  return (
    <span className={cn("inline-flex min-w-0 items-center gap-2", className)}>
      <NPicker {...choice} />
      <TodayChip control today={today} on={withToday} onChange={setWithToday} />
    </span>
  );
}
