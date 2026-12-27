import { useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Download } from "lucide-react";
import { benchmarkName, pct } from "@/lib/analysis";
import { legendPaths, pathColor } from "@/lib/eventPaths";
import { fiscalLabel, sessionLabel } from "@/lib/events";
import { formatDay } from "@/lib/format";
import type { ChartHandle } from "@/lib/useChart";
import { axisOffset } from "@/components/events/eventChart";
import type { EventStudy } from "@/components/events/eventStudy";
import { PathChart } from "@/components/events/PathChart";
import { ChartSpace } from "@/components/layout/chart-space";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { toggled, type LegendItem } from "@/components/ui/chart-frame";
import { ChartLegend } from "@/components/ui/chart-legend";
import { IconButton } from "@/components/ui/icon-button";
import { Segmented } from "@/components/ui/segmented";
import { Select } from "@/components/ui/select";
import { Checkbox } from "@/components/ui/switch";

/** How many paths the legend names before the rest fold behind one item. */
const NAMED = 12;
const LIMITS = ["4", "8", "all"] as const;
const DIRECTIONS = ["", "up", "down"] as const;

/** The market and the sector in a legend, each to show or hide in its own chart. */
export function referenceItems({ benchmark, sector }: Pick<EventStudy, "benchmark" | "sector">): LegendItem[] {
  return [
    ...(benchmark ? [{ key: "benchmark", label: benchmarkName(benchmark), mark: "dash" as const, color: "var(--muted-foreground)", toggle: true }] : []),
    ...(sector ? [{ key: "sector", label: sector, mark: "dot" as const, color: "var(--muted-foreground)", toggle: true }] : []),
  ];
}

/** Each event's path around its first session, over the median and the middle half of all of them. */
export function PathCard({ study }: { study: EventStudy }) {
  const { t } = useTranslation();
  const chart = useRef<ChartHandle>(null);
  // Series hidden from the legend, the path pointed at there, and whether it names every path.
  const [off, setOff] = useState<string[]>([]);
  const [hovered, setHovered] = useState<string | null>(null);
  const [every, setEvery] = useState(false);
  const { result, benchmark, session, chosen, hidden, selected, update, paths } = study;
  const { rows } = paths;
  const last = result.path.at(-1);
  const title = t("ui.events.path.title", { ticker: result.symbol });
  const medianLabel = t(session ? "ui.events.paths.median_session" : "ui.events.paths.median_all", {
    count: result.event_count, session: sessionLabel(session ?? "unknown"),
  });
  const folded = legendPaths(rows, chosen, NAMED);
  const named = every ? legendPaths(rows, chosen, Infinity) : folded;
  const legend = useMemo((): LegendItem[] => [
    { key: "median", label: medianLabel, mark: "line", color: "var(--foreground)", toggle: true },
    { key: "band", label: t("ui.chart.middle_half"), mark: "band", color: "var(--muted-foreground)", toggle: true },
    ...referenceItems(study),
    ...named.listed.map((row) => ({
      key: `path:${row.id}`, label: `${fiscalLabel(row) || row.name} · ${formatDay(row.date)}`, mark: "line" as const,
      color: pathColor(row, { up: "var(--up)", down: "var(--down)", none: "var(--muted-foreground)" }),
      toggle: true, pressed: chosen.includes(row.id),
    })),
    ...(folded.rest > 0 ? [{ key: "more", toggle: true, expanded: every, hint: t("ui.chart.more_paths_hint"),
      label: every ? t("ui.chart.fewer_paths") : t("ui.chart.more_paths", { count: named.rest }) }] : []),
  ], [medianLabel, study, named, folded.rest, every, chosen, t]);
  const onToggle = (key: string) => {
    setHovered(null);
    if (key === "more") setEvery(!every);
    else if (key.startsWith("path:")) study.pickNamed(key.slice(5));
    else setOff(toggled(off, key));
  };
  return (
    <Card id="e-path" title={title} info={t("ui.events.path_legend")}
      note={[session && t("ui.events.paths.of_session", { session: sessionLabel(session) }),
        last?.median != null && t("ui.chart.path_end", { offset: axisOffset(last.offset), median: pct(last.median, 2), count: last.n })].filter(Boolean).join(" · ")}
      actions={<IconButton label={t("ui.events.save_picture")} onClick={() => chart.current?.save()}><Download /></IconButton>}>
      <div data-testid="event-path-controls" className="flex flex-wrap items-center gap-x-3 gap-y-1.5 text-table">
        <Segmented label={t("ui.events.paths.count")} value={Number.isFinite(paths.limit) ? String(paths.limit) : "all"}
          options={LIMITS.map((value) => ({ value, label: t(`ui.events.paths.recent_${value}`) }))}
          onValue={(value) => update({ path_limit: value })} />
        <Select aria-label={t("ui.events.paths.direction")} value={paths.direction}
          options={DIRECTIONS.map((value) => ({ value, label: t(`ui.events.paths.${value || "both"}`) }))}
          onValue={(value) => update({ path_direction: value || null })} />
        <Checkbox checked={paths.only} onChecked={(only) => update({ path_only: only ? "1" : null })}>
          {t("ui.events.paths.only", { count: result.rows.filter((row) => chosen.includes(row.id)).length })}
        </Checkbox>
        {/* Always there: coming with the first choice it would push the chart from under the pointer. */}
        <Button variant="link" size="control" className="px-0 font-medium" disabled={!chosen.length && !hidden.length}
          onClick={study.clear}>{t("ui.events.paths.clear")}</Button>
        <span role="status" className="text-caption text-muted-foreground">{t("ui.events.paths.shown", { count: rows.length })}</span>
      </div>
      <ChartLegend items={legend} hidden={off} onToggle={onToggle} className="mt-1"
        onHover={(key) => setHovered(key?.startsWith("path:") ? key.slice(5) : null)} />
      <ChartSpace size="tall" className="mt-1">
        <PathChart ref={chart} rows={rows} medianLabel={medianLabel} result={result} benchmark={benchmark} off={off} title={title}
          selected={rows.some((row) => row.id === selected) ? selected : null}
          chosen={rows.filter((row) => chosen.includes(row.id)).map((row) => row.id)}
          highlight={named.listed.some((row) => row.id === hovered) ? hovered : null}
          onSelect={study.pickDrawn} />
      </ChartSpace>
      <p className="mt-1 text-caption text-muted-foreground">{t(rows.length ? "ui.events.paths.hint" : "ui.events.paths.empty")}</p>
    </Card>
  );
}
