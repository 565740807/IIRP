import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import type { Basis } from "@/lib/analysis";
import {
  chartPathChange, legendPathChange, pathParams, visibleEventPaths, withParams, type ParamChanges,
} from "@/lib/eventPaths";
import { eventFilters, type EventAnalysis, type EventKind } from "@/lib/events";

/** How the list of events is read: their changes, against what was expected, or by date. */
export type EventView = "changes" | "expectations" | "timeline";

/**
 * What the blocks of an event result share: the ticker in focus, the measure of the
 * distributions, and the events chosen in the link: highlighted (``selected``) and added to the
 * path chart (``chosen``). The measure starts over with another analysis. Null until a ticker has
 * been computed.
 */
export function useEventStudy({ kind, analysis, focused, onFocus }: {
  kind: EventKind; analysis: EventAnalysis | undefined; focused: string; onFocus: (symbol: string) => void;
}) {
  const [params, setParams] = useSearchParams();
  const [measure, setMeasure] = useState<{ id: string; basis: Basis } | null>(null);
  const results = useMemo(() => analysis?.tickers.flatMap((item) => (item.result ? [item.result] : [])) ?? [], [analysis]);
  const result = results.find((item) => item.symbol === focused) ?? results[0];
  const [view, setView] = useState<EventView>("changes");
  const [located, setLocated] = useState<string | null>(null);
  useEffect(() => {
    if (!located) return;
    // The line may still have to be drawn, in another view or further down the list.
    let left = 30;
    let frame = 0;
    const find = () => {
      const row = document.querySelector<HTMLElement>(`#e-events [data-row-id="${CSS.escape(located)}"]`);
      if (!row && left--) { frame = requestAnimationFrame(find); return; }
      const target = row ?? document.getElementById("e-events");
      document.querySelectorAll("[data-result-target]").forEach((item) => item.removeAttribute("data-result-target"));
      target?.setAttribute("data-result-target", located);
      target?.scrollIntoView({ block: "center", behavior: "instant" });
      target?.animate([{ outline: "3px solid var(--primary)" }, { outline: "3px solid transparent" }], { duration: 2400 });
      (target?.closest<HTMLElement>("[data-list]") ?? target)?.focus({ preventScroll: true });
      setLocated(null);
    };
    frame = requestAnimationFrame(find);
    return () => cancelAnimationFrame(frame);
  }, [located]);
  if (!analysis || !result) return null;
  const { chosen, hidden, active: selected } = pathParams(params);
  // Each change starts from the address itself, not from this render: the router commits a
  // navigation in a transition, so a second click can arrive before the first one has rendered.
  const update = (changes: ParamChanges | ((now: ReturnType<typeof pathParams>) => ParamChanges)) =>
    setParams(() => {
      const now = new URLSearchParams(window.location.search);
      return withParams(now, typeof changes === "function" ? changes(pathParams(now)) : changes);
    }, { replace: true });
  const shownAgain = (hidden: string[], id: string) => hidden.filter((item) => item !== id);
  const limit = params.get("path_limit") === "all" ? Infinity : params.get("path_limit") === "8" ? 8 : 4;
  const direction = params.get("path_direction") ?? "";
  const only = params.get("path_only") === "1";
  return {
    kind, analysis, results, result, onFocus,
    benchmark: analysis.benchmark ?? null,
    sector: result.sector?.symbol ?? null,
    session: eventFilters(params).session,
    basis: measure?.id === analysis.id ? measure.basis : "absolute" as Basis,
    setBasis: (basis: Basis) => setMeasure({ id: analysis.id, basis }),
    chosen, hidden, selected, update,
    /** The events drawn as paths, and what decides them. */
    paths: { limit, direction, only, rows: visibleEventPaths(result.rows, limit, direction, chosen, hidden, only) },
    /** Highlights an event everywhere, with its path, going to its ticker; again: no longer. */
    select: (id: string) => {
      const owner = results.find((item) => item.rows.some((row) => row.id === id));
      update(({ chosen, hidden, active }) => ({
        ...(owner && owner.symbol !== focused ? { t: owner.symbol } : {}), path_active: active === id ? null : id,
        path_id: chosen.includes(id) ? chosen : [...chosen, id], path_hide: shownAgain(hidden, id) }));
    },
    /** Adds an event to the paths, highlighted, or takes it out. */
    toggle: (id: string) => update(({ chosen, hidden, active }) => {
      const removing = chosen.includes(id);
      return { path_id: removing ? chosen.filter((item) => item !== id) : [...chosen, id],
        path_hide: removing ? [...shownAgain(hidden, id), id] : shownAgain(hidden, id),
        path_active: removing ? active === id ? null : active : id };
    }),
    /** A click on a path in the legend, or in the chart (null: beside every line). */
    pickNamed: (id: string) => update(({ chosen, hidden, active }) =>
      ({ ...legendPathChange(id, chosen, active), path_hide: shownAgain(hidden, id) })),
    pickDrawn: (id: string | null) => update(id ? ({ chosen, hidden, active }) =>
      ({ ...chartPathChange(id, chosen, active), path_hide: shownAgain(hidden, id) }) : { path_active: null }),
    clear: () => update({ path_id: null, path_hide: null, path_active: null, path_only: null }),
    /** Highlights an event without drawing its path. */
    mark: (id: string) => update({ path_active: id }),
    view, setView,
    /** Goes to one event's line from a key figure. */
    onLocate: (id: string) => {
      update({ path_active: id });
      setView("changes");
      setLocated(id);
    },
  };
}
export type EventStudy = NonNullable<ReturnType<typeof useEventStudy>>;
