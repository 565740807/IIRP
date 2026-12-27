import { useTranslation } from "react-i18next";
import { ChevronDown, CircleAlert, Download, LoaderCircle } from "lucide-react";
import { exportHref, isActive, pendingNote, type Analysis, type SeasonalKind } from "@/lib/analysis";
import { PriceSource } from "@/components/analysis/CacheTimes";
import { SectorBadge } from "@/components/analysis/References";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Chip } from "@/components/ui/chip";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";

/** Before the first research: what the page answers and how to start one. */
export function Empty({ kind }: { kind: SeasonalKind }) {
  const { t } = useTranslation();
  return (
    <Card title={t(`ui.analysis.empty.${kind}_title`)}>
      <p className="text-body text-muted-foreground">{t(`ui.analysis.empty.${kind}_body`)}</p>
    </Card>
  );
}

/** Where the prices of a result come from, or that they are being fetched again. */
export function ResultSource({ analysis, refreshing }: { analysis: Analysis; refreshing: boolean }) {
  const fresh = analysis.freshness;
  return (
    <PriceSource
      sources={fresh?.sources ?? []}
      expires={fresh?.price_expires_at}
      cutoff={fresh?.research_cutoff}
      note={fresh?.note && pendingNote(fresh.note) ? fresh.note : null}
      refreshing={refreshing}
      recomputing={!!fresh?.expired && isActive(analysis)}
    />
  );
}

/** The result as CSV files, which keep it after its prices are deleted. */
export function ExportMenu({ analysis }: { analysis: Analysis }) {
  const { t } = useTranslation();
  if (!analysis.results.length) return null;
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
            <a href={exportHref(analysis.id, table)} download>{t(`ui.analysis.export_${table}`)}</a>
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

/** Which of several tickers the page shows; one still being computed cannot be chosen yet. */
export function TickerChips({ analysis, focused, onFocus }: { analysis: Analysis; focused: string; onFocus: (symbol: string) => void }) {
  const { t } = useTranslation();
  const steps = new Map((analysis.progress ?? []).map((item) => [item.symbol, item.step]));
  const symbols = (analysis.params.tickers as string[] | undefined) ?? analysis.results.map((item) => item.symbol);
  if (symbols.length < 2 || !analysis.results.length) return null;
  return (
    <div className="flex flex-wrap gap-1.5" role="group" aria-label={t("ui.analysis.form.tickers")}>
      {symbols.map((symbol) => {
        const result = analysis.results.find((item) => item.symbol === symbol);
        const failed = !result && steps.get(symbol) === "failed";
        return (
          <Chip key={symbol} data-ticker={symbol} pressed={focused === symbol} disabled={!result}
            onClick={() => onFocus(symbol)}
            label={<><span className="font-semibold tabular-nums">{symbol}</span>
              <SectorBadge selected={focused === symbol} reference={result?.data.metadata.sector} /></>}>
            {failed ? <CircleAlert className="size-3.5 text-destructive" aria-hidden />
              : !result && <LoaderCircle className="size-3.5 motion-safe:animate-spin" aria-hidden />}
          </Chip>
        );
      })}
    </div>
  );
}
