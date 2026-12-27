import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";
import { ChevronDown, CircleAlert, Download, LoaderCircle } from "lucide-react";
import { useGuest } from "@/lib/access";
import { pendingNote } from "@/lib/analysis";
import {
  exportHref, selectedSectorBenchmark, type EventAnalysis, type EventFilters, type EventKind,
} from "@/lib/events";
import { referenceSummary, type SummaryItem } from "@/components/analysis/AnalysisLayout";
import { PriceSource } from "@/components/analysis/CacheTimes";
import { SectorBadge } from "@/components/analysis/References";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Chip } from "@/components/ui/chip";
import { FoldSection } from "@/components/ui/fold";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";

/** How to start one, before any result. */
export function EmptyEvents({ kind }: { kind: EventKind }) {
  const { t } = useTranslation();
  // A guest's earnings start from the prompt: fetching the dates is the owner's.
  const guest = useGuest();
  const body = kind === "earnings" && guest ? "earnings_guest_body" : `${kind}_body`;
  return (
    <Card title={t(`ui.events.empty.${kind}_title`)}>
      <p className="text-body text-muted-foreground">{t(`ui.events.empty.${body}`)}</p>
    </Card>
  );
}

/** The tickers of the analysis, one of them shown; those still working or failed say so. */
export function TickerChips({ analysis, focused, onFocus }: { analysis: EventAnalysis; focused: string; onFocus: (symbol: string) => void }) {
  const { t } = useTranslation();
  const steps = new Map(analysis.progress.map((item) => [item.symbol, item.step]));
  if (analysis.tickers.length < 2 || !analysis.tickers.some((item) => item.result)) return null;
  return (
    <div className="flex flex-wrap gap-1.5" role="group" aria-label={t("ui.analysis.form.tickers")}>
      {analysis.tickers.map(({ symbol, result }) => (
        <Chip key={symbol} data-ticker={symbol} pressed={focused === symbol} disabled={!result}
          onClick={() => onFocus(symbol)}
          label={<><span className="font-semibold tabular-nums">{symbol}</span>
            <SectorBadge selected={focused === symbol} reference={result?.sector} /></>}>
          {!result && (steps.get(symbol) === "failed"
            ? <CircleAlert className="size-3.5 text-destructive" aria-hidden />
            : <LoaderCircle className="size-3.5 motion-safe:animate-spin" aria-hidden />)}
        </Chip>
      ))}
    </div>
  );
}

/** Where the prices of a result come from, or that they are being fetched again. */
export function EventSource({ analysis, refreshing }: { analysis: EventAnalysis; refreshing: boolean }) {
  const fresh = analysis.freshness;
  return (
    <PriceSource sources={fresh.sources ?? []} expires={fresh.price_expires_at} cutoff={analysis.cutoff_date}
      note={fresh.note && pendingNote(fresh.note) ? fresh.note : null} refreshing={refreshing} />
  );
}

/** The result as CSV files, which keep it after its prices are deleted; filtered as shown. */
export function EventExport({ analysis, filters }: { analysis: EventAnalysis; filters: EventFilters }) {
  const { t } = useTranslation();
  if (!analysis.tickers.some((item) => item.result)) return null;
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button type="button" size="control" variant="outline" data-export>
          <Download />{t("ui.analysis.export")}<ChevronDown />
        </Button>
      </PopoverTrigger>
      <PopoverContent className="flex w-56 flex-col gap-1 rounded-control p-2">
        {(["stats", "detail"] as const).map((table) => (
          <Button key={table} asChild size="control" variant="ghost" className="justify-start">
            <a href={exportHref(analysis.id, table, filters)} download>{t(`ui.analysis.export_${table}`)}</a>
          </Button>
        ))}
        {/* Shown with today's provisional bar, the files still hold the saved result. */}
        {analysis.today?.status === "included" && (
          <p className="px-control-x py-1 text-caption text-muted-foreground">{t("ui.analysis.export_saved")}</p>
        )}
      </PopoverContent>
    </Popover>
  );
}

/** How the numbers are calculated; last on the page and folded. */
export function EventMethod({ n }: { n: number }) {
  const { t } = useTranslation();
  const items = ["r", "base", "windows", "overlap", "candle", "path", "benchmark", "up", "quartiles", "missing", "prices", "cache", "context", "surprise", "macro"];
  return (
    <FoldSection id="events.method" title={t("ui.analysis.method.title")}>
      <ul className="list-disc space-y-1 pl-5 text-table text-muted-foreground">
        {items.map((item) => <li key={item}>{t(`ui.events.method.${item}`, { n })}</li>)}
      </ul>
    </FoldSection>
  );
}

/** "Dates SEC 30 · AI 2": where an earnings set's dates come from, counted by the server. */
function dateSources(analysis: EventAnalysis, t: TFunction): SummaryItem[] {
  const counts = Object.entries(analysis.date_sources ?? {});
  if (!counts.length) return [];
  const label = (source: string) => t(`ui.events.dates.provider.${source}`);
  const sources = counts.length === 1 ? label(counts[0][0])
    : counts.map(([source, count]) => `${label(source)} ${count}`).join(" · ");
  return [{ key: "date_source", text: t("ui.events.summary.date_source", { sources }) }];
}

/** The summary line of an event analysis beside its tickers, as it was run. */
export function summaryOf(analysis: EventAnalysis, t: TFunction): SummaryItem[] {
  return [
    { key: "events", field: "events",
      text: t("ui.events.summary.events", { count: analysis.event_count }) },
    ...dateSources(analysis, t),
    { key: "n", field: "n", text: t("ui.events.summary.n", { n: analysis.n }) },
    ...referenceSummary(analysis.benchmark ?? null, selectedSectorBenchmark(analysis)),
  ];
}
