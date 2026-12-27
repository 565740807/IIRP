import { useMemo, useState } from "react";
import { SPANS, useChartDrawing, useEntityChart, type Span } from "@/lib/entityChart";
import { monthsBefore, todayEt } from "@/lib/insiderPrefs";

/**
 * The month of this year the reader chose in the heat ("2026-10"), shaded on the page's chart,
 * whose span widens to show it as far as ``spans`` go; chosen again it is taken back. Another
 * ``id`` (a stock, an index) starts without one. ``since``: the first day the spans can show.
 */
export function useMonthMark(id: string, spans: readonly Span[] = Object.keys(SPANS) as Span[]) {
  const chart = useEntityChart();
  const [state, setState] = useState<{ id: string; month: string } | null>(null);
  const marked = state?.id === id ? state.month : null;
  useChartDrawing("month", useMemo(() => marked
    ? { bands: [{ start: `${marked}-01`, end: `${marked}-31`, tone: "focus" as const, label: "" }] } : null, [marked]));
  return {
    marked,
    since: monthsBefore(todayEt(), Math.max(...spans.map((span) => SPANS[span]))),
    onMark: (month: string) => {
      setState(month === marked ? null : { id, month });
      if (month !== marked) chart.reach(`${month}-01`, spans);
    },
  };
}
