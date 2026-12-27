import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { BarChart3 } from "lucide-react";
import { YearCandles } from "@/components/analysis/YearCandles";
import { Button } from "@/components/ui/button";
import { LargeView } from "@/components/ui/large-view";
import { ReadState, type Read } from "@/components/ui/read-state";
import { SignedValue } from "@/components/ui/signed-value";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { benchmarkName, monthName, pct } from "@/lib/analysis";
import { rotationName, type Rotation } from "@/lib/rotation";
import { rotationAnalysisLink, type Level } from "@/lib/sectorState";
import { ratioTint, times } from "./rotationHeat";

export type OpenCell = { id: string; month: number };

/**
 * One ETF's month year by year: a candle per year (first open → last close, the period's high and
 * low, ^GSPC's change as a dash) and each year's change, excess, activity and volume ratio. Every
 * number comes from the rotation's detail for that month; until it arrives the view waits.
 */
export function RotationYears({ data, level, open, onClose, read }: {
  data: Rotation; level: Level; open: OpenCell | null; onClose: () => void;
  /** The read the month's detail comes with: its failure shows here, with a retry. */
  read: Omit<Read<Rotation>, "data">;
}) {
  const { t } = useTranslation();
  const detail = data.detail?.month === open?.month ? data.detail : null;
  const row = detail?.rows.find((entry) => entry.id === open?.id);
  const item = data.items.find((entry) => entry.id === open?.id);
  const month = open ? monthName(open.month) : "";
  return (
    <LargeView open={open != null} onOpenChange={(next) => { if (!next) onClose(); }}
      title={t("ui.rotation.years_dialog.title", { name: item ? `${item.etf} · ${rotationName(level, item.id)}` : "", month })}
      actions={item && <Button asChild variant="outline" size="control">
        <Link to={rotationAnalysisLink(item.etf, data.years, { month: open?.month })}><BarChart3 />{t("ui.rotation.monthly")}</Link></Button>}>
      <ReadState read={{ ...read, data: row }} skeleton="chart">{(found) => <div className="space-y-3" data-rotation-years={item!.etf}>
        <p className="text-muted-foreground">{found.stats ? t("ui.rotation.years_dialog.facts", {
          median: pct(found.stats.median), up: found.stats.up, n: found.stats.n,
          excess: pct(found.stats.median_excess), activity: times(found.activity), volume: times(found.volume),
        }) : t("ui.rotation.cell_empty")}</p>
        <YearCandles candles={found.years} cross={false} benchmark={data.benchmark} height={260}
          title={t("ui.rotation.years_dialog.chart", { etf: item!.etf, month })} />
        <Table label={t("ui.analysis.toc.years")}>
          <TableHeader><TableRow>
            <TableHead name>{t("ui.analysis.col.year")}</TableHead>
            <TableHead numeric>{t("ui.analysis.col.change")}</TableHead>
            <TableHead numeric>{t("ui.analysis.col.excess")}</TableHead>
            <TableHead numeric>{t("ui.rotation.heat.activity")}</TableHead>
            <TableHead numeric>{t("ui.rotation.heat.volume")}</TableHead>
          </TableRow></TableHeader>
          <TableBody>{[...found.years].reverse().map((year) => <TableRow key={year.year}>
            <TableCell name>{year.year}{year.status === "in_progress" ? "*" : ""}
              {year.current && <span className="ml-1 text-caption text-muted-foreground">{t("ui.rotation.not_counted")}</span>}</TableCell>
            <TableCell numeric><SignedValue as="ratio" value={year.change} /></TableCell>
            <TableCell numeric><SignedValue as="ratio" value={year.excess} /></TableCell>
            <TableCell numeric style={ratioTint(year.activity, data.activity_center)}>{times(year.activity)}</TableCell>
            <TableCell numeric style={ratioTint(year.volume, data.volume_center)}>{times(year.volume)}</TableCell>
          </TableRow>)}</TableBody>
        </Table>
        <p className="text-caption text-muted-foreground">{t("ui.rotation.years_dialog.note", { benchmark: benchmarkName(data.benchmark) })}</p>
      </div>}</ReadState>
    </LargeView>
  );
}
