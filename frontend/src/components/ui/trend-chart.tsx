import type { Ref } from "react";
import {
  PriceChart, type Band, type Bar, type DayLine, type DayNote, type Marker,
} from "@/components/insider/PriceChart";
import type { ChartRead } from "@/components/insider/chartReading";
import { useChartTheme, type ChartTone } from "@/lib/chartTheme";
import type { ChartLayer } from "@/lib/entityExtensions";
import type { TodayCandle } from "@/lib/todayCandle";
import type { ChartHandle } from "@/lib/useChart";

export type { Band, Bar, ChartRead, DayLine, DayNote, Marker };

/**
 * A stock's or an index's daily prices as a line or candles, with the marks the other price charts
 * take: insider trades, day lines, shaded stretches, features' layers, today's unfinished session
 * and the overnight price. Pointing anywhere, or dragging a finger along it, reads that session: in
 * the chart's own hover text, or through ``onRead`` in the page's header. A drag up or down scrolls
 * the page.
 */
export function TrendChart({ label, kind = "line", tone, onRead, height = "100%", ref, ...drawn }: {
  bars: Bar[];
  /** What the chart shows, for screen readers and as the name of a saved picture. */
  label: string;
  kind?: "line" | "candles";
  tone?: ChartTone;
  onRead?: (read: ChartRead | null) => void;
  height?: number | string;
  markers?: Marker[];
  notes?: readonly DayNote[];
  layers?: readonly ChartLayer[];
  lines?: DayLine[];
  bands?: Band[];
  today?: TodayCandle | null;
  overnight?: { price: number; label: string } | null;
  selected?: string | null;
  onSelect?: (id: string) => void;
  zoom?: boolean;
  ref?: Ref<ChartHandle>;
}) {
  const theme = useChartTheme();
  return <PriceChart {...drawn} height={height}
    reading={{ theme, kind, tone, onRead, label, ref }} />;
}
