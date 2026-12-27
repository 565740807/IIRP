import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { client, unwrap, type Schemas } from "@/lib/api-client";
import { formatDay, formatNumber } from "@/lib/format";
import { usePageVisible } from "@/lib/refresh";
import { Card } from "@/components/ui/card";
import { ReadState } from "@/components/ui/read-state";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

type Count = Schemas["SourceRequestCount"];
// The shared sources first; any other source follows in name order.
const ORDER = ["sec", "yahoo", "index_lists"];

const errors = (row: Count) => row.status_4xx + row.status_5xx + row.timeouts + row.failures;
const rank = (source: string) => (ORDER.includes(source) ? ORDER.indexOf(source) : ORDER.length);

/** The days by source: each cell is the day's count with its errors beside it, split on hover or a tap. */
function Counts({ data }: { data: Schemas["SourceRequestsOutput"] }) {
  const { t } = useTranslation();
  const cells = new Map(data.items.map((row) => [`${row.source}|${row.day}`, row]));
  const sources = [...new Set(data.items.map((row) => row.source))]
    .sort((a, b) => rank(a) - rank(b) || a.localeCompare(b));
  const cell = (source: string, day: string) => {
    const row = cells.get(`${source}|${day}`);
    if (!row) return <TableCell key={source} numeric className="text-muted-foreground">—</TableCell>;
    const failed = errors(row);
    const tip = t("ui.data.requests.cell_tip", {
      ok: formatNumber(row.status_2xx, 0), client: formatNumber(row.status_4xx, 0),
      server: formatNumber(row.status_5xx, 0), timeouts: formatNumber(row.timeouts, 0),
      failures: formatNumber(row.failures, 0), size: formatNumber(row.bytes / 1024 ** 2, 1),
    });
    return (
      <TableCell key={source} numeric title={tip}>
        {formatNumber(row.requests, 0)}
        {failed > 0 && <span className="ml-1 text-warn">{t("ui.data.requests.errors", { count: failed })}</span>}
      </TableCell>
    );
  };
  return (
    <Table label={t("ui.data.requests.title")} data-testid="source-requests">
      <TableHeader>
        <TableRow>
          <TableHead name>{t("ui.data.requests.day")}</TableHead>
          {sources.map((source) => (
            <TableHead key={source} numeric>{t(`ui.data.requests.source.${source}`, { defaultValue: source })}</TableHead>
          ))}
        </TableRow>
      </TableHeader>
      <TableBody>
        {data.days.map((day) => (
          <TableRow key={day}>
            <TableCell name className="whitespace-nowrap">{formatDay(day, { year: false })}</TableCell>
            {sources.map((source) => cell(source, day))}
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

/**
 * Outbound requests per source and US Eastern day for the last 14 days, so each source's daily
 * volume can be checked against its limit.
 */
export function RequestCounts() {
  const { t } = useTranslation();
  const visible = usePageVisible();
  const query = useQuery({
    queryKey: ["source-requests"],
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/system/requests", { signal })),
    refetchInterval: visible ? 60_000 : false,
  });
  const today = query.data?.items.filter((row) => row.day === query.data!.days[0]) ?? [];
  return (
    <Card title={t("ui.data.requests.title")} info={t("ui.data.requests.note")}
      note={query.data && t("ui.data.requests.today", {
        requests: formatNumber(today.reduce((sum, row) => sum + row.requests, 0), 0),
        errors: today.reduce((sum, row) => sum + errors(row), 0),
      })}>
      <ReadState read={query} skeleton="list" empty={(data) => !data.items.length && { title: t("ui.data.requests.empty") }}>
        {(data) => <Counts data={data} />}
      </ReadState>
    </Card>
  );
}
