import { formatDay, formatNumber } from "@/lib/format";
import { actionLabel, readableCase, side } from "@/lib/insider";
import type { Bar, DayNote, Marker } from "./PriceChart";
import { splitText } from "./SplitMark";
import { money, price, type Trade } from "./tradeText";

type Translate = Parameters<typeof actionLabel>[1];

const owners = (row: Trade) => row.owners.map((item) => readableCase(item.name)).join(", ");
const charted = (rows: readonly Trade[]) =>
  rows.filter((row) => side(row) && row.transaction_date && !row.date_anomaly);

/**
 * Purchases and sales as chart triangles at the trade price (else the day's close),
 * sized by amount against the largest one shown.
 */
export function insiderMarkers(
  rows: readonly Trade[], bars: readonly Bar[], t: Translate,
): Marker[] {
  const closes = new Map(bars.map((bar) => [bar.date, Number(bar.close)]));
  const trades = charted(rows);
  const largest = Math.max(1, ...trades.map((row) => Math.abs(Number(row.amount ?? 0))));
  return trades.flatMap((row) => {
    const day = row.transaction_date!;
    const level = row.price != null ? Number(row.price) : closes.get(day);
    if (level == null || !Number.isFinite(level)) return [];
    const amount = row.amount
      ? ` · ${money(row.amount, row.currency, false, undefined, true)}` : "";
    return [{
      id: row.id,
      date: day,
      price: level,
      side: side(row)!,
      size: 9 + 13 * Math.sqrt(Math.abs(Number(row.amount ?? 0)) / largest),
      label: `${formatDay(row.transaction_date)} · ${owners(row)}<br/>${actionLabel(row, t)}`
        + ` · ${formatNumber(row.shares, 0)} @ ${price(row.price, row.currency)}${amount}`
        + (row.split ? `<br/>${splitText(row.split, t, row.currency)}` : ""),
    }];
  });
}

/** One hover line per purchase or sale, under the candle of its day. */
export function insiderNotes(rows: readonly Trade[], t: Translate): DayNote[] {
  return charted(rows).map((row) => ({
    date: row.transaction_date!,
    side: side(row)!,
    text: `${owners(row)} · ${actionLabel(row, t)}`
      + (row.amount ? ` · ${money(row.amount, row.currency, false, undefined, true)}` : ""),
  }));
}
