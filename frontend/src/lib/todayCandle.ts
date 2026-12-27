import type { Schemas } from "@/lib/api-client";

export type TodayCandle = Schemas["TodayCandle"];

/**
 * A chart's dates with the provisional candle of the current session appended
 * when it is newer than the last saved bar; ``shown`` is that candle, or null.
 * Display only: callers draw it and never compute with it.
 */
export function withToday(bars: readonly { date: string }[], today: TodayCandle | null | undefined) {
  const shown = today && (!bars.length || today.date > bars[bars.length - 1].date) ? today : null;
  return { dates: [...bars.map((bar) => bar.date), ...(shown ? [shown.date] : [])], shown };
}
