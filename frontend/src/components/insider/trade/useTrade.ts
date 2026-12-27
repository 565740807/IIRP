import { useEffect, useMemo } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useMaySave } from "@/lib/access";
import { client, unwrap, type Schemas } from "@/lib/api-client";
import { side } from "@/lib/insider";
import { todayEt } from "@/lib/insiderPrefs";
import { keepAcross, useAskedFor } from "@/lib/keepRead";
import { holdToday, todayPoll } from "@/lib/today";
import { useIncludeToday } from "@/lib/viewPrefs";
import { etDay } from "@/lib/watchlist";
import { useInsiderN } from "@/lib/windows";
import type { Band, Bar, DayLine, Marker } from "@/components/ui/trend-chart";
import type { Trade } from "@/components/insider/tradeText";

export type TradeRecord = Trade & {
  footnotes?: { id: string; text: string }[];
  security_title?: string | null;
  amendments?: { id: string; action: string; original_event_id?: string | null }[];
};

/** The windows around one day (the trade's, or the filing's): the server's values and states. */
type Window = {
  baseline_date?: string | null; before_n?: string | null; after_n?: string | null;
  before_date?: string | null; after_date?: string | null;
  before_status?: string | null; after_status?: string | null;
};
type Context = Schemas["PriceContext"] & {
  ticker?: string; identity?: string; bars?: Bar[]; accepted_at?: string | null;
};

/** The server's window status as a cell change (pending, intraday, missing or a value). */
function change(window: Window | null | undefined, which: "before" | "after") {
  if (!window?.baseline_date) return null;
  const start = which === "before" ? window.before_date : window.baseline_date;
  const end = which === "before" ? window.baseline_date : window.after_date;
  const status = which === "before" ? window.before_status : window.after_status;
  const later = (end ?? "") > (start ?? "") ? end : start;
  return {
    value: which === "before" ? window.before_n : window.after_n,
    start_date: start,
    end_date: end,
    status: status === "available" || status === "provisional" ? status
      : status === "not_yet_formed" ? (later === todayEt() ? "intraday" : "pending") : "missing",
  };
}

const STATUS = { READY: "ready", FETCHING: "fetching", NOT_FETCHED: "not_fetched" } as const;

/**
 * One Form 4 trade with the prices around it, for its page and its preview. Without prices yet
 * they are asked for once (one request, 24-hour cache); a guest without an identity sees what is
 * saved. ``n`` is the number of sessions the shown windows are over.
 */
export function useTrade(id: string) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const maySave = useMaySave();
  const { n: chosen } = useInsiderN();
  const [withToday] = useIncludeToday();
  const queryKey = ["transaction", id, chosen, withToday];
  const ask = useMutation({
    mutationFn: () => unwrap(client.POST("/api/v1/insider/prices", { body: { n: chosen, foreground: true,
      items: [{ ticker: row!.ticker!, date: row!.transaction_date!, issuer_id: row!.issuer_id }] } })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["transaction", id] }),
  });
  const query = useQuery({
    queryKey,
    queryFn: async ({ signal }) => {
      const next = await unwrap(client.GET("/api/v1/transactions/{transaction_id}",
        { params: { path: { transaction_id: id },
          query: { n: chosen, ...(withToday ? {} : { today: false }) } }, signal }));
      // While the chart's next quote is on its way, the windows with today stay (``holdToday``).
      const previous = queryClient.getQueryData<typeof next>(queryKey)?.data.price_context;
      const priceContext = holdToday(previous, next.data.price_context);
      return { ...next, data: { ...next.data, price_context: priceContext } };
    },
    placeholderData: keepAcross(queryKey, 2, 3),
    refetchInterval: (state) => {
      const context = state.state.data?.data.price_context;
      if (context?.status === "FETCHING" || (context?.status === "NOT_FETCHED" && ask.isSuccess)) return 3000;
      // Read again as the chart's quote refreshes while a window ends on today's session.
      const reaches = !!context?.today && context.today.status !== "none";
      return reaches && todayPoll(context, document.hidden);
    },
  });
  const n = useAskedFor(query, chosen);
  const row = query.data?.data.transaction as TradeRecord | undefined;
  const context = query.data?.data.price_context as Context | undefined;
  const needed = maySave && context?.status === "NOT_FETCHED" && !!row?.ticker && !!row.transaction_date;
  useEffect(() => {
    if (needed && ask.isIdle) ask.mutate();
  }, [needed, ask]);

  const trade = context?.transaction as Window | null | undefined;
  const disclosure = context?.disclosure as Window | null | undefined;
  // Only the filing's day is known, not when SEC accepted it.
  const dateOnly = row?.accepted_at_basis === "filing_date";
  // What the chart draws besides the prices, kept while the trade reads the same: a new list
  // redraws the chart and closes its hover text.
  const marks = useMemo(() => {
    const filed = row?.accepted_at ? etDay(row.accepted_at) : null;
    const lines: DayLine[] = [
      ...(row?.transaction_date ? [{ date: row.transaction_date, label: t("ui.detail.line.trade") }] : []),
      ...(filed ? [{ date: filed, label: t(dateOnly ? "ui.detail.line.filed_date" : "ui.detail.line.filed") }] : []),
    ];
    // The n sessions before and after the trade, and after the filing, shaded behind the prices.
    const band = (tone: Band["tone"], start?: string | null, end?: string | null): Band[] => start && end
      ? [{ start, end, tone, label: t(`ui.window.band.${tone}`, { n }) }] : [];
    const bands = [
      ...band("before", trade?.before_date, trade?.baseline_date),
      ...band("after", trade?.baseline_date, trade?.after_date),
      ...band("published", disclosure?.baseline_date, disclosure?.after_date),
    ];
    const direction = row && side(row);
    const level = row?.price ?? context?.bars?.find((bar) => bar.date === row?.transaction_date)?.close;
    const markers: Marker[] = row && direction && row.transaction_date && !row.date_anomaly && level != null
      ? [{ id: row.id, date: row.transaction_date, price: Number(level), side: direction, size: 16,
        label: t(`ui.trade_side.${direction}`) }] : [];
    return { lines, bands, markers };
  }, [row, context, trade, disclosure, dateOnly, n, t]);

  return {
    query, ask, asks: maySave, n, row, context, dateOnly, ...marks,
    /** The ticker's price state, as the window cells and the chart's waiting words take it. */
    prices: {
      status: STATUS[context?.status as keyof typeof STATUS] ?? "unavailable" as const,
      reason: context?.reason,
    },
    /** The filing's code is not in SEC's list for this company yet. */
    unconfirmed: !!context?.ticker && context.identity !== "confirmed",
    windows: ([["trade", trade], ["disclosure", disclosure]] as const).map(([basis, window]) => ({
      basis, day: window?.baseline_date, before: change(window, "before"), after: change(window, "after"),
    })),
  };
}

export type TradeRead = ReturnType<typeof useTrade>;
/** A trade that has been read. */
export type ReadTrade = TradeRead & { row: TradeRecord; context: Context };
