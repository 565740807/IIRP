import { useQuery, useQueryClient } from "@tanstack/react-query";
import i18n from "@/i18n";
import { keepAcross } from "@/lib/keepRead";
import { client, unwrap, type Schemas } from "@/lib/api-client";
import { holdToday, todayPoll, type Held } from "@/lib/today";
import type { Level, RankBasis } from "./sectorState";

/**
 * Sector rotation: month-by-month (or one interval) ranks of the sectors or
 * the industry groups, computed by the backend from the long-term daily store.
 * Every number and rank comes from the server; this file only reads and labels.
 */
export type Rotation = Schemas["SectorRotation"];
export type RotationPeriod = Schemas["RotationPeriod"];
export type RotationDetail = Schemas["RotationDetail"];
export type RotationRow = Schemas["RotationRow"];
export type RotationCell = Schemas["RotationCell"];
export type RotationLeader = Schemas["RotationLeader"];

export type RotationChoice = {
  level: Level;
  rank: RankBasis;
  years: number;
  /** Monthly: the month shown in full (null for this month). */
  month?: number | null;
  /** Interval: start and end month-day. */
  interval?: { start: string; end: string } | null;
};

function rotationQuery(choice: RotationChoice) {
  return {
    level: choice.level, rank_by: choice.rank, years: choice.years,
    ...(choice.interval ? { kind: "interval" as const, start: choice.interval.start, end: choice.interval.end }
      : { kind: "monthly" as const, ...(choice.month ? { month: choice.month } : {}) }),
  };
}

export function useRotation(choice: RotationChoice, enabled = true) {
  const query = rotationQuery(choice);
  const queryKey = ["sector-rotation", query];
  return useQuery({
    queryKey,
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/sectors/rotation", { params: { query }, signal })),
    enabled,
    // Another month or basis keeps the table on screen until the new ranks arrive,
    // but another level or kind starts empty.
    placeholderData: keepAcross(queryKey, "rank_by", "years", "month", "start", "end"),
    staleTime: 5 * 60 * 1000,
  });
}

/**
 * The ranks with today's unfinished session as a provisional bar, while the reader includes
 * it and the saved read says today can be added: read again as new quotes arrive, not saved.
 */
export function useRotationToday(
  choice: RotationChoice, saved: Rotation | undefined, include: boolean,
) {
  const queryClient = useQueryClient();
  const query = rotationQuery(choice);
  const queryKey = ["sector-rotation-today", query];
  return useQuery({
    queryKey,
    enabled: include && saved?.today?.status === "excluded",
    // While a new quote is on its way, the last read with today stays (``holdToday``).
    queryFn: async ({ signal }) => holdToday(queryClient.getQueryData<Held<Rotation>>(queryKey),
      await unwrap(client.POST("/api/v1/sectors/rotation/today", { params: { query }, signal }))),
    refetchInterval: (state) => todayPoll(state.state.data, document.hidden),
  });
}

/** The value a row is ranked by: its median change or its median excess over the S&P 500. */
export function rankedValue(stats: { median?: string | null; median_excess?: string | null } | null | undefined, rank: RankBasis) {
  return (rank === "absolute" ? stats?.median : stats?.median_excess) ?? null;
}

/** A year's value on the ranked basis. */
export function yearValue(entry: { change?: string | null; excess?: string | null }, rank: RankBasis) {
  return (rank === "absolute" ? entry.change : entry.excess) ?? null;
}

/** The year still running, listed beside the counted ones. */
export const currentYear = (row: RotationRow) => row.years.find((entry) => entry.current);

/** This year's place in the period and how many places above (+) or below (−) the usual one it is,
 * by the server's ranks; null without both. */
export function yearPlace(row: RotationRow) {
  const rank = currentYear(row)?.rank;
  return rank == null || row.rank == null ? null : { rank, moved: row.rank - rank };
}

/** Display name of a sector or industry group. */
export function rotationName(level: Level, id: string, short = false) {
  return i18n.t(level === "group" ? `ui.sectors.group.${id}` : short ? `ui.sectors.short.${id}` : `ui.sectors.name.${id}`);
}
