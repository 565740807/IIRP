import { useTranslation } from "react-i18next";
import { useGuest } from "@/lib/access";
import { formatEt } from "@/lib/format";
import { useStatusParts, useStripQuotes } from "@/lib/marketStrip";
import { useRefresh } from "@/lib/refresh";
import { PageHead } from "@/components/layout/page-head";
import { QuoteNotice } from "@/components/ui/notice";
import { RefreshError } from "@/components/ui/states";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

/** Whether the market is live, closed, overnight, updating or delayed (which quotes and why on
 * hover) and when the quotes were updated. */
function MarketTime() {
  const { query, quotes, updating } = useStripQuotes();
  const parts = useStatusParts(quotes, updating);
  // read-ok: this line is where a refresh of the quotes that failed is said.
  if (query.error) return <RefreshError error={query.error} className="text-destructive" />;
  if (!parts) return null;
  return (
    <span role="status" data-market-status className="flex min-w-0 items-center gap-x-2">
      {parts.state}
      {parts.time && (
        <Tooltip>
          <TooltipTrigger asChild>
            <span tabIndex={0} className="shrink-0 cursor-default tabular-nums" data-market-status-time>
              {parts.time}</span>
          </TooltipTrigger>
          <TooltipContent className="max-w-sm flex-col items-start">{parts.late}</TooltipContent>
        </Tooltip>
      )}
    </span>
  );
}

export function HomeHead() {
  const { t } = useTranslation();
  return <PageHead title={t("ui.home.title")} time={<MarketTime />} />;
}

/** Over the page while the S&P 500's own quote is late: then the whole page's prices are. One
 * other instrument that is late says so on its tile and in the head. */
export function LateQuotes() {
  const { quotes, updating } = useStripQuotes();
  const { refreshing, checkNow } = useRefresh();
  const guest = useGuest();
  const index = quotes.find((quote) => quote.symbol === "^GSPC");
  if (!index || updating || index.freshness !== "delayed") return null;
  return <QuoteNotice kind="delayed" asOf={formatEt(index.source_time ?? index.fetched_at)}
    onRefresh={guest ? undefined : checkNow} refreshing={refreshing} />;
}
