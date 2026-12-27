import { useMemo } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { BarChart3 } from "lucide-react";
import { UpShare } from "@/components/analysis/UpShare";
import { Card } from "@/components/ui/card";
import { DataList, type ListColumn } from "@/components/ui/data-list";
import { IconButton } from "@/components/ui/icon-button";
import { useListColumns } from "@/components/ui/list-columns";
import { SignedValue } from "@/components/ui/signed-value";
import { currentYear, rotationName, yearPlace, yearValue, type Rotation, type RotationDetail, type RotationRow } from "@/lib/rotation";
import { rotationAnalysisLink, type Level, type RankBasis } from "@/lib/sectorState";
import { sortNumber } from "@/lib/tableSort";
import { cn } from "@/lib/utils";

export type Choice = { level: Level; rank: RankBasis; years: number };
const share = ({ count, n }: { count: number; n: number }) => n ? count / n : null;
const number = (value: string | null | undefined) => sortNumber(value) ?? null;

/** Places above or below the usual one. */
function Moved({ moved }: { moved: number }) {
  if (!moved) return null;
  return <span className={cn("ml-1", moved > 0 ? "text-up" : "text-down")} data-rotation-moved={moved}>
    {moved > 0 ? "▲" : "▼"}{Math.abs(moved)}</span>;
}

function useRankingColumns({ data, detail, choice }: { data: Rotation; detail: RotationDetail; choice: Choice }) {
  const { t } = useTranslation();
  const interval = data.kind === "interval";
  return useMemo((): ListColumn<RotationRow>[] => {
    const change = (id: string, head: string, of: (row: RotationRow) => string | null | undefined, more: Partial<ListColumn<RotationRow>>): ListColumn<RotationRow> =>
      ({ id, head, min: 64, numeric: true, sort: (row) => number(of(row)), cell: (row) => <SignedValue as="ratio" value={of(row)} />, ...more });
    const count = (id: "top" | "bottom", priority: number): ListColumn<RotationRow> =>
      ({ id, head: t(`ui.rotation.col.${id}`), info: t(`ui.rotation.col.${id}_tip`), min: 62, numeric: true, priority,
        sort: (row) => share(row[id]), cell: (row) => row[id].n ? `${row[id].count}/${row[id].n}` : "—" });
    return [
      { id: "rank", head: t("ui.rotation.col.rank"), info: t(`ui.rotation.col.rank_tip.${choice.rank}`), min: 68, grow: 0, asc: true,
        sort: (row) => row.rank ?? null, cell: (row) => <span className="font-semibold tabular-nums">{row.rank ?? "—"}</span> },
      { id: "name", head: t(`ui.rotation.col.name.${choice.level}`), min: 104, grow: 2, priority: 0, wrap: true, asc: true,
        sort: (row) => rotationName(choice.level, row.id), cell: (row) => <>
          <span className="block font-medium">{rotationName(choice.level, row.id)}</span>
          <span className="block text-caption text-muted-foreground">{row.etf}
            {row.status === "no_prices" && <> · {t("ui.rotation.no_prices_short")}</>}</span></> },
      change("median", t("ui.analysis.col.median"), (row) => row.stats?.median, { priority: 0 }),
      change("mean", t("ui.analysis.col.mean"), (row) => row.stats?.mean, { hidden: true }),
      { id: "up", head: t("ui.analysis.col.up"), info: t("ui.analysis.col.up_tip"), min: 112, numeric: true, priority: 2, wrap: true,
        sort: (row) => row.stats?.n ? row.stats.up / row.stats.n : null, cell: (row) => row.stats ? <UpShare stats={row.stats} /> : "—" },
      change("excess", t("ui.rotation.col.excess"), (row) => row.stats?.median_excess, { info: t("ui.rotation.col.excess_tip"), min: 92, priority: 3 }),
      { id: "beat", head: t("ui.rotation.col.beat"), min: 72, numeric: true, hidden: true,
        sort: (row) => row.stats?.paired_n ? row.stats.beat / row.stats.paired_n : null,
        cell: (row) => row.stats?.paired_n ? `${row.stats.beat}/${row.stats.paired_n}` : "—" },
      count("top", 5), count("bottom", 6),
      { id: "place", head: t("ui.rotation.col.place", { year: data.current_year }), info: t("ui.rotation.col.place_tip"), min: 76, numeric: true,
        priority: 1, asc: true, sort: (row) => yearPlace(row)?.rank ?? null, cell: (row) => {
          const place = yearPlace(row);
          return place ? <>{place.rank}<Moved moved={place.moved} /></> : "—";
        } },
      { id: "current", head: t("ui.rotation.col.current", { year: data.current_year }), info: t(`ui.rotation.col.current_tip.${choice.rank}`),
        min: 76, numeric: true, hidden: true, sort: (row) => number(yearValue(currentYear(row) ?? {}, choice.rank)),
        cell: (row) => {
          const entry = currentYear(row);
          return <span title={entry && entry.status !== "complete" ? t(`ui.analysis.status.${entry.status}`) : undefined}>
            <SignedValue as="ratio" value={entry && yearValue(entry, choice.rank)} />{entry?.status === "in_progress" && "*"}</span>;
        } },
      { id: "open", head: <span className="sr-only">{t("ui.sectors.column.etf")}</span>, label: t("ui.rotation.open_column"), min: 32, grow: 0, priority: 0, cell: (row) => {
        const label = t(interval ? "ui.rotation.open_interval" : "ui.rotation.open_monthly", { etf: row.etf });
        return <IconButton asChild label={label}><Link data-rotation-open={row.etf} to={rotationAnalysisLink(row.etf, data.years,
          interval ? { start: detail.start_mmdd, end: detail.end_mmdd } : { month: detail.month })}><BarChart3 /></Link></IconButton>;
      } },
    ];
  }, [t, choice.level, choice.rank, data.years, data.current_year, detail.month, detail.start_mmdd, detail.end_mmdd, interval]);
}

/** The chosen period's rows, by the server's rank; a row is marked in the box plot, too. Enlarged, with
 * every column. */
export function RotationRanking({ title, updating, note, selected, onSelect, ...shown }: {
  data: Rotation; detail: RotationDetail; choice: Choice; title: string; updating: boolean;
  /** Under the rows: which have fewer years than asked. */
  note: string | null; selected: string | null; onSelect: (id: string) => void;
}) {
  const { t } = useTranslation();
  const all = useRankingColumns(shown);
  const { columns, settings } = useListColumns("rotation.ranking", all);
  const every = useMemo(() => all.map((column) => ({ ...column, hidden: false })), [all]);
  const list = (columns: readonly ListColumn<RotationRow>[]) => <DataList label={title} height="page" rows={shown.detail.rows}
    rowId={(row) => row.id} columns={columns} defaultSort={{ id: "rank", desc: false }} selected={selected} onSelect={onSelect} />;
  return <Card id="r-ranking" title={title} info={t(`ui.rotation.ranking_hint.${shown.choice.rank}`)} updating={updating} actions={settings} zoom={list(every)}>
    {list(columns)}
    {note && <p className="pt-2 text-caption text-muted-foreground">{note}</p>}
  </Card>;
}
