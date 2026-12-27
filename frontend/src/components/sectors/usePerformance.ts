import { useCallback, useMemo } from "react";
import { useSearchParams } from "react-router-dom";
import { usePreview } from "@/components/ui/preview-pane";
import type { ListSort } from "@/components/ui/data-list";
import { useKeptChoice } from "@/lib/keptChoice";
import {
  DEFAULT_STATE, parseSectorState, rankedGroups, sectorSearch, useSectorGroups, useSectors,
  type SectorGroupItem, type SectorState, type SortColumn,
} from "@/lib/sectors";
import { useInsiderSectors } from "./InsiderNet";

/** The page's choices, all of them in its address. */
export function useSectorState(etfs: readonly string[], sectors: readonly string[]) {
  const [params, setParams] = useSearchParams();
  const state = useMemo(() => parseSectorState(params, etfs, sectors), [params, etfs, sectors]);
  /** Level changes add a history entry, so the browser's Back returns to the previous level. */
  const update = useCallback((changes: Partial<SectorState>, { push = false } = {}) => {
    setParams(new URLSearchParams(sectorSearch({ ...state, ...changes })), { replace: !push });
  }, [state, setParams]);
  return [state, update] as const;
}

/** Whether a group (its primary or a reference row) is among the selected ETFs. */
const groupSelected = (item: SectorGroupItem, selected: readonly string[]) =>
  (item.etf != null && selected.includes(item.etf)) || item.alternates.some((row) => selected.includes(row.etf));

const NONE: never[] = [];

/** What the performance page shows: the level's rows, its choices and the chosen row. */
export function usePerformance() {
  const { query, error } = useSectors({ foreground: true });
  const data = query.data;
  const etfs = useMemo(() => [...(data?.quote_symbols ?? []), ...(data?.group_etfs ?? [])], [data?.quote_symbols, data?.group_etfs]);
  const sectorIds = data?.sector_ids ?? NONE;
  const [state, update] = useSectorState(etfs, sectorIds);
  const { selected, onlySelected } = state;
  const grouped = state.level === "group";
  const groups = useSectorGroups(state.sector, grouped);
  const groupData = groups.data;
  // The tables' Insider column and the preview read saved trades and classifications only.
  const insiderRead = useInsiderSectors(true);
  const insider = insiderRead.data;
  const sectors = useMemo(() => (data?.items ?? NONE).filter((item) => !onlySelected || selected.includes(item.etf)),
    [data, onlySelected, selected]);
  const groupItems = useMemo(() => (groupData?.items ?? NONE).filter((item) => !onlySelected || groupSelected(item, selected)),
    [groupData, onlySelected, selected]);
  const toggle = useCallback((etf: string) => {
    const next = selected.includes(etf) ? selected.filter((value) => value !== etf) : [...selected, etf];
    update({ selected: next, onlySelected: onlySelected && next.length > 0 });
  }, [selected, onlySelected, update]);
  const setSort = useCallback((sort: ListSort | null) => update(sort ? { sort: sort.id as SortColumn, desc: sort.desc }
    : { sort: DEFAULT_STATE.sort, desc: DEFAULT_STATE.desc }), [update]);
  const drill = useCallback((sector: string | null) => update({ level: "group", sector }, { push: true }), [update]);
  const sort = useMemo(() => ({ id: state.sort, desc: state.desc }), [state.sort, state.desc]);
  const [choice, choose] = useKeptChoice(`sectors.${state.level}`);
  const preview = usePreview();
  // The ETFs of the level on screen: the sectors', or the ranked groups' primaries.
  const levelEtfs = grouped ? rankedGroups(groupData?.items ?? NONE).map((item) => item.etf) : (data?.items ?? NONE).map((item) => item.etf);
  return {
    state, update, grouped, data, groupData, sectors, groupItems, insider, insiderRead, sectorIds, levelEtfs,
    read: grouped ? groups.query : query,
    /** Quotes or daily prices that could not be asked for, beside what is on screen. */
    late: grouped ? groups.error : error,
    /** The sectors' ETFs whose daily prices are on their way; a group's have a line of their own. */
    pending: grouped ? 0 : data?.prices_pending.length ?? 0,
    toggle, drill, choice, choose, preview, sort, setSort,
  };
}
export type Performance = ReturnType<typeof usePerformance>;
