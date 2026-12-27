import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";
import { tm } from "@/i18n";
import { parseTickers } from "@/lib/analysis";
import { RUNNABLE, type Review, type useTickerReview } from "@/lib/tickerReview";
import { Button } from "@/components/ui/button";

type Item = Review["items"][number];

/** One line for every runnable code: all new, some new, or all known locally. */
function summary(t: TFunction, normal: Item[], unknown: Item[]) {
  const values = { count: normal.length, unknown: unknown.length };
  if (unknown.length === normal.length) return t("ui.analysis.tickers.first_use", values);
  if (unknown.length) return t("ui.analysis.tickers.mixed", values);
  return `${t("ui.analysis.tickers.summary", values)} · ${t("ui.analysis.tickers.details")}`;
}

export function TickerReview({ text, review, onCorrect }: {
  text: string; review: ReturnType<typeof useTickerReview>; onCorrect?: (text: string) => void;
}) {
  const { t } = useTranslation(["analysis", "translation"]);
  const symbols = parseTickers(text);
  if (!symbols.length) return null;
  const items = review.data?.items ?? [];
  const normal = items.filter(item => RUNNABLE.includes(item.status));
  const unknown = normal.filter(item => item.status === "unknown");
  const exceptional = items.filter(item => !RUNNABLE.includes(item.status));
  const suggestions = review.data?.suggestions ?? [];
  const blocking = suggestions.some(item => item.blocking);
  return <div className="w-full space-y-1 text-table" data-ticker-review aria-live="polite">
    {!review.data && <p className="text-muted-foreground">
      {t("ui.analysis.tickers.parsed", { symbols: symbols.join(", ") })}
      {review.pending && <span className="sr-only">{t("ui.analysis.tickers.checking")}</span>}
    </p>}
    {!!normal.length && <details className="text-muted-foreground">
      <summary className="flex min-h-control cursor-pointer items-center">{summary(t, normal, unknown)}</summary>
      {normal.map(item => <p key={item.symbol} data-ticker-status={item.status}>{tm(item.message)}</p>)}
    </details>}
    {exceptional.map(item =>
      <p key={item.symbol} className="text-destructive" data-ticker-status={item.status}>{tm(item.message)}</p>)}
    {onCorrect && suggestions.map((suggestion, i) =>
      <Button key={i} type="button" size="control" variant="outline"
        className="h-auto min-h-control max-w-full py-1 text-left break-words whitespace-normal"
        onClick={() => onCorrect(suggestion.replacement)}>
        {t("ui.analysis.tickers.suggest", { symbol: suggestion.symbol, parts: suggestion.parts })}
      </Button>)}
    {!!suggestions.length && <p className="text-muted-foreground">
      {t(blocking ? "ui.analysis.tickers.separate" : "ui.analysis.tickers.optional")}
    </p>}
    {review.error && <div role="alert">
      <p>{review.error.message}</p>
      <Button type="button" size="control" variant="outline" onClick={() => void review.check()}>
        {t("ui.analysis.tickers.retry")}
      </Button>
    </div>}
  </div>;
}
