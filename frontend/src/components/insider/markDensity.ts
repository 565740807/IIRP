import type { Marker } from "./PriceChart";

/**
 * How trade marks are drawn: one triangle per trade at its price ("trade"), or, when that would
 * cover the candles, one per side and day, week or month in a band under them.
 */
export type MarkMode = "trade" | "day" | "week" | "month";
/** Trades of one side in one period, drawn as one mark in the band. */
export type MarkGroup = {
  id: string;
  /** The session the mark sits on: the middle one of its period. */
  date: string;
  side: Marker["side"];
  /** Trades in the group, oldest first, as the markers gave them. */
  members: Marker[];
  /** Pixels across the period, the room the mark and its count have. */
  slot: number;
};

// A triangle's footprint on the plot with its gap, in pixels.
const MARK_PX = 16;
// Marks covering more than this share of the plot's width move off the candles.
const CROWDED = 0.55;
// The narrowest period a merged mark gets, in pixels.
const SLOT_PX = 12;
// Sessions in a week and a month, for the width of their periods.
const SESSIONS = { trade: 1, day: 1, week: 5, month: 21 } as const;

/**
 * The mode for ``marked`` sessions with trades among ``bars`` candles drawn ``width`` pixels
 * wide. The marks cover ``marked / bars`` of the candles, each ``MARK_PX / bar`` of its own
 * width: while that covers at most ``CROWDED`` of the plot each trade keeps its triangle (so
 * candles of 29 pixels or more always do); otherwise trades merge by the shortest period at
 * least ``SLOT_PX`` wide.
 */
export function markMode(marked: number, bars: number, width: number): MarkMode {
  if (!bars || width <= 0) return "trade";
  const bar = width / bars;
  if (marked * MARK_PX <= width * CROWDED) return "trade";
  if (bar >= SLOT_PX) return "day";
  return bar * SESSIONS.week >= SLOT_PX ? "week" : "month";
}

/** The period a session falls in: itself, its week's Monday or its month. */
export function periodOf(day: string, mode: MarkMode) {
  if (mode === "month") return day.slice(0, 7);
  if (mode !== "week") return day;
  const date = new Date(`${day}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() - ((date.getUTCDay() + 6) % 7));
  return date.toISOString().slice(0, 10);
}

/**
 * Markers already placed on sessions of ``dates`` (oldest first) merged by side and period,
 * each group on the middle session of its period, ``bar`` pixels being one candle's width.
 */
export function groupMarks(markers: readonly Marker[], mode: Exclude<MarkMode, "trade">,
  dates: readonly string[], bar: number): MarkGroup[] {
  const sessions = new Map<string, string[]>();
  for (const day of dates) {
    const key = periodOf(day, mode);
    sessions.set(key, [...(sessions.get(key) ?? []), day]);
  }
  const groups = new Map<string, MarkGroup>();
  for (const marker of markers) {
    const period = periodOf(marker.date, mode);
    const key = `${marker.side}:${period}`;
    const days = sessions.get(period) ?? [marker.date];
    const group = groups.get(key) ?? {
      id: key, date: days[Math.floor((days.length - 1) / 2)], side: marker.side, members: [],
      slot: bar * SESSIONS[mode],
    };
    group.members.push(marker);
    groups.set(key, group);
  }
  return [...groups.values()];
}

/** A merged mark's size: larger with more trades, within its period's room. */
export function groupSize(count: number, slot: number) {
  const room = Math.max(7, Math.min(14, slot - 2));
  return Math.min(room, 7 + 2.5 * Math.log2(count));
}
