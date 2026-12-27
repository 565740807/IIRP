import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { tm } from "@/i18n";
import { formatCompact, formatDay, formatMoney } from "@/lib/format";
import type { Range } from "@/lib/insiderPrefs";
import type { EntityHistoryRead } from "@/components/entity/useEntityHistory";
import { Conclusion } from "@/components/ui/conclusion";
import { Skeleton } from "@/components/ui/skeleton";

type History = NonNullable<EntityHistoryRead["data"]>;

/** "Last 6 months: sold 277K shares, $92.12M in total; bought …", from the server's sums. The
 * range named is the one the trades were read for. */
function Sentence({ data, range }: { data: History; range: Range }) {
  const { t } = useTranslation();
  const scope = range.mode === "months" ? t("ui.entity.scope.months", { count: range.months })
    : range.mode === "count" ? t("ui.entity.scope.count", { count: data.total })
      : t("ui.entity.scope.dates", { start: formatDay(range.start, { year: true }), end: formatDay(range.end, { year: true }) });
  const parts = (["sell", "buy"] as const).flatMap((side): ReactNode[] => {
    const total = data.headline.find((item) => item.side === side);
    if (!total) return [];
    const currency = total.currencies === 1 && total.currency && total.currency !== "USD" ? total.currency : undefined;
    return [<span key={side} className={side === "buy" ? "text-up" : "text-down"}>
      {t(`ui.entity.headline.${side}_person`, { count: total.owners, shares: formatCompact(total.shares),
        amount: total.known_amount == null ? "—" : formatMoney(total.known_amount, { trimZeros: true, currency }) })}
    </span>];
  });
  return <>{scope} {parts.length ? parts.flatMap((part, index) =>
    index ? [<span key="and">{t("ui.entity.headline.separator")}</span>, part] : [part]) : t("ui.entity.headline.none")}</>;
}

/** What the range's trades add up to: a sentence with the net beside it, and under it the filings
 * counted and what the sums leave out. */
export function PersonAnswer({ read: { id, data, shownRange } }: { read: EntityHistoryRead }) {
  const { t } = useTranslation();
  if (!data) return <div className="py-2"><Skeleton className="h-8 w-2/3" /></div>;
  if (!data.items.length) return null;
  const left = data.headline.flatMap((total) => [
    total.missing_price_rows > 0 && t("ui.entity.headline.partial", { count: total.missing_price_rows }), tm(total.message)])
    .filter(Boolean);
  return (
    <Conclusion id={id} figures={data.net == null ? [] : [{ key: "net", label: t("ui.overview.stats.net"),
      value: formatMoney(data.net, { signed: true, trimZeros: true, currency: data.net_currency && data.net_currency !== "USD" ? data.net_currency : undefined }) }]}
      note={<span data-person-counts>{t("ui.entity.headline.rows", { count: data.total, filings: data.filings ?? 0 })}{left.map((text, index) =>
        <span key={index}> {text}</span>)}</span>}>
      <Sentence data={data} range={shownRange} />
    </Conclusion>
  );
}
