import { useState } from "react";
import { useTranslation } from "react-i18next";
import { type Schemas } from "@/lib/api-client";
import { monthName } from "@/lib/analysis";
import { formatDay, formatPrice } from "@/lib/format";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { FactList } from "@/components/ui/fact-list";
import { LargeView } from "@/components/ui/large-view";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

/** Annual extrema and counts are computed from daily high/low prices by the server. */
export function AnnualExtrema({ data }: { data: Schemas["AnnualExtrema"] }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const point = (item: Schemas["Extremum"]) => `${formatDay(item.date, { year: true })} · ${formatPrice(item.price)}`;
  const title = t("ui.analysis.extrema.title", { n: data.n });
  return (
    <Card id="a-extrema" title={title}
      info={<>{t("ui.analysis.extrema.method")}
        {data.incomplete_years.length > 0 && ` ${t("ui.analysis.extrema.missing", { years: data.incomplete_years.join(", ") })}`}</>}>
      <FactList facts={(["high", "low"] as const).map((field) => ({ key: field, label: t(`ui.analysis.extrema.${field}`),
        value: data.n ? data[`${field}_months`].filter((month) => month.count > 0)
          .map((month) => t("ui.analysis.extrema.count", { month: monthName(month.month), count: month.count }))
          .join(t("ui.analysis.extrema.join")) : t("ui.analysis.extrema.empty") }))} />
      {data.current && <p className="mt-2 text-caption text-muted-foreground">
        {t("ui.analysis.extrema.current", { year: data.current.year, high: point(data.current.high), low: point(data.current.low) })}</p>}
      {data.years.length > 0 && (
        <Button size="control" variant="outline" className="mt-2 self-start" data-extrema-years onClick={() => setOpen(true)}>
          {t("ui.analysis.extrema.details")}</Button>
      )}
      <LargeView open={open} onOpenChange={setOpen} title={title}>
        <Table label={title}>
          <TableHeader><TableRow>
            <TableHead name>{t("ui.analysis.col.year")}</TableHead>
            <TableHead numeric>{t("ui.analysis.extrema.high_price")}</TableHead>
            <TableHead numeric>{t("ui.analysis.extrema.low_price")}</TableHead>
          </TableRow></TableHeader>
          <TableBody>{[...data.years].reverse().map((row) => (
            <TableRow key={row.year}>
              <TableCell name>{row.year}</TableCell>
              <TableCell numeric>{point(row.high)}</TableCell>
              <TableCell numeric>{point(row.low)}</TableCell>
            </TableRow>
          ))}</TableBody>
        </Table>
      </LargeView>
    </Card>
  );
}
