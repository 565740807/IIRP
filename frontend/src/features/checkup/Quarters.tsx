import { useTranslation } from "react-i18next";
import { formatCompact, formatDay, formatMoney, formatNumber } from "@/lib/format";
import type { CheckupQuarter } from "./api";

const SERIES = ["revenue", "net_income", "cfo", "shares", "debt_ratio"] as const;
type Series = typeof SERIES[number];
const WIDTH = 200, HEIGHT = 56;

const day = (value: string | null | undefined) => formatDay(value, { year: true, numeric: true });
const shown = (series: Series, value: number) => series === "debt_ratio" ? `${formatNumber(value * 100, 1)}%`
  : series === "shares" ? formatCompact(value) : formatMoney(value);

/** One series by quarter, the latest in ink: bars from zero for flows (a loss hangs under the
 * line), a line for the share count and the ratio, whose changes are small beside their size. */
function Mini({ quarters, series }: { quarters: readonly CheckupQuarter[]; series: Series }) {
  const { t } = useTranslation();
  const points = quarters.map((quarter) => quarter[series] ?? null);
  const known = points.filter((value): value is number => value != null);
  const last = points.reduce<number>((found, value, index) => value == null ? found : index, -1);
  const bars = series !== "shares" && series !== "debt_ratio";
  const [low, high] = [Math.min(...known, ...bars ? [0] : []), Math.max(...known, ...bars ? [0] : [])];
  const spread = high - low || Math.abs(high) || 1;
  // The line keeps off the edges.
  const pad = bars ? 0 : spread * 0.1;
  const y = (value: number) => HEIGHT - ((value - low + pad) / (spread + pad * 2)) * HEIGHT;
  const step = WIDTH / Math.max(points.length, 1);
  const name = t(`ui.checkup.history.${series}`);
  return (
    <figure className="min-w-0" data-checkup-history={series}>
      <figcaption className="flex flex-wrap items-baseline justify-between gap-x-2 text-table">
        <span className="min-w-0 font-medium">{name}</span>
        <span className="text-caption text-muted-foreground tabular-nums">
          {last < 0 ? "—" : shown(series, points[last]!)}</span>
      </figcaption>
      {known.length ? <svg viewBox={`0 0 ${WIDTH} ${HEIGHT}`} preserveAspectRatio="none" className="mt-1 h-14 w-full"
        role="img" aria-label={name}>
        {bars ? points.map((value, index) => value == null ? null : <rect key={index} data-loss={value < 0 || undefined}
          x={index * step + step * 0.12} width={step * 0.76}
          y={Math.min(y(value), y(0))} height={Math.max(Math.abs(y(value) - y(0)), 0.5)}
          className={index === last ? "fill-foreground" : "fill-neutral-mark"} />)
          : <polyline fill="none" strokeWidth={1.5} vectorEffect="non-scaling-stroke" className="stroke-foreground"
            points={points.flatMap((value, index) => value == null ? [] : [`${index * step + step / 2},${y(value)}`]).join(" ")} />}
        {bars && <line x1={0} x2={WIDTH} y1={y(0)} y2={y(0)} strokeWidth={1} vectorEffect="non-scaling-stroke" className="stroke-border" />}
      </svg> : <div className="grid h-14 place-items-center text-caption text-muted-foreground">—</div>}
      <div className="flex justify-between gap-2 text-caption text-muted-foreground tabular-nums" data-checkup-axis>
        <span>{day(quarters[0]?.end)}</span><span>{day(quarters.at(-1)?.end)}</span>
      </div>
    </figure>
  );
}

/** Five years of the figures behind the checkup. */
export function Quarters({ quarters }: { quarters: readonly CheckupQuarter[] }) {
  const { t } = useTranslation();
  if (!quarters.length) return <p className="text-body text-muted-foreground">{t("ui.checkup.history.none")}</p>;
  return (
    <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,10rem),1fr))] gap-x-4 gap-y-3">
      {SERIES.map((series) => <Mini key={series} quarters={quarters} series={series} />)}
    </div>
  );
}
