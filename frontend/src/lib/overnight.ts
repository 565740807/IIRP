import { useQuery } from "@tanstack/react-query";
import i18n from "@/i18n";
import { client, unwrap, type Schemas } from "@/lib/api-client";
import { directionClass, formatDay, formatEt, formatPrice, formatSignedRatio } from "@/lib/format";

/**
 * A stock's overnight trading as the server gives it (``shown_overnight``): from 20:00 Eastern
 * before a session until its open, the latest trade, none for the night, or hidden from a guest;
 * null at other times. For display only: never a daily bar or a calculation.
 */
export type Overnight = Schemas["OvernightTrade"];

/** The trade's words and numbers: "Overnight 348.95 +0.22%", its time when quiet, and on hover
 * the time, the session it counts toward and the source. Null without a trade. */
export function overnightTrade(overnight: Overnight | null | undefined, currency?: string | null) {
  if (overnight?.state !== "trade" || overnight.price == null) return null;
  const time = formatEt(overnight.at, { date: false, zone: false });
  return {
    label: overnight.quiet ? i18n.t("ui.overnight.at", { time }) : i18n.t("ui.overnight.label"),
    price: formatPrice(overnight.price, currency),
    change: overnight.change == null ? "" : formatSignedRatio(overnight.change, 2),
    tone: directionClass(overnight.change),
    time,
    title: i18n.t("ui.overnight.tip", {
      time: formatEt(overnight.at), day: formatDay(overnight.session_day, { year: false }),
      source: overnight.source ?? "—",
    }),
  };
}

/** A stock's saved price, today's change and overnight trading (the stock header's read, one
 * query shared by the chart and the home strip); local reads only. */
export function useStockToday(ticker: string | null | undefined) {
  return useQuery({
    queryKey: ["stock-today", ticker],
    enabled: !!ticker,
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/insider/quotes/{symbol}",
      { params: { path: { symbol: ticker! } }, signal })),
  });
}
