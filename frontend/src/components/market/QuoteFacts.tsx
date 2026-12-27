import { useTranslation } from "react-i18next";
import { tm } from "@/i18n";
import type { Schemas } from "@/lib/api-client";
import { formatDay, formatEt, formatLocal, formatNumber } from "@/lib/format";
import { Card } from "@/components/ui/card";
import { FactList } from "@/components/ui/fact-list";
import { Skeleton } from "@/components/ui/skeleton";

/** Loading: the title and the facts at the height they will have. */
export const QUOTE_SHAPE = (
  <div className="grid gap-2">
    <Skeleton className="mb-1 h-6 w-1/4" />
    {Array.from({ length: 4 }, (_, index) => <Skeleton key={index} className="h-6 w-full" />)}
    <Skeleton className="mb-block-y h-9 w-full" />
  </div>
);

/** What the value in the head rests on: its time, the close it is compared with, the session, and
 * in a line the kind of instrument, the delay, the basis and the source. */
export function QuoteFacts({ data }: { data: Schemas["MarketDetailOutput"] }) {
  const { t } = useTranslation();
  const { quote } = data;
  const time = (value: string) => <span title={t("ui.time.local", { time: formatLocal(value) })}>{formatEt(value)}</span>;
  const basis = [data.instrument && tm(data.instrument), data.delay && tm(data.delay), quote.baseline && tm(quote.baseline),
    data.source].filter(Boolean).join(" · ");
  return (
    <Card plain id="quote" title={t("ui.market_detail.quote")}>
      <FactList facts={[
        { key: "previous", label: t("ui.market_detail.previous_close"), value: quote.previous_close == null ? null : <>
          {formatNumber(quote.previous_close, 2)}{quote.baseline_date && <span className="text-muted-foreground">
            {" · "}{formatDay(quote.baseline_date, { year: false })}</span>}</> },
        { key: "as-of", label: t(quote.status === "DAILY" ? "ui.market_detail.as_of_daily" : "ui.market_detail.as_of"),
          value: quote.status !== "DAILY" && quote.source_time ? time(quote.source_time) : quote.as_of && formatDay(quote.as_of) },
        { key: "session", label: t("ui.market_detail.session"), value: quote.session
          && `${formatEt(quote.session.start, { date: false, zone: false })} – ${formatEt(quote.session.end, { date: false })}` },
        { key: "fetched", label: t("ui.market_detail.fetched"), value: quote.fetched_at && time(quote.fetched_at) },
      ]} />
      {basis && <p className="mt-2 pb-block-y text-caption text-muted-foreground" data-quote-basis>{basis}</p>}
    </Card>
  );
}
