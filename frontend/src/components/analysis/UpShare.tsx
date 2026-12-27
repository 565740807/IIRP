import { useTranslation } from "react-i18next";
import { share } from "@/lib/analysis";
import { cn } from "@/lib/utils";

type Stats = {
  n: number; up: number; up_ratio?: string | null; up_low?: string | null; up_high?: string | null;
};

/**
 * Up years as "7/10 (70%)" with the 95% interval as a grey second value: under it,
 * or after it on the same line (``inline``) where rows stay one line high.
 */
export function UpShare({ stats, inline = false }: { stats: Stats; inline?: boolean }) {
  const { t } = useTranslation();
  if (!stats.n) return <>—</>;
  return (
    <span className={cn("inline-flex leading-snug",
      inline ? "items-baseline gap-1.5 whitespace-nowrap" : "flex-col")}>
      <strong className="tabular-nums">
        {t("ui.analysis.up_count", { up: stats.up, n: stats.n, ratio: share(stats.up_ratio) })}
      </strong>
      <span className="text-xs font-normal text-muted-foreground">
        {t("ui.analysis.col.up_interval", { low: share(stats.up_low), high: share(stats.up_high) })}
      </span>
    </span>
  );
}
