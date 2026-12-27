/**
 * Display choices remembered in this browser only: which columns a table shows,
 * how tall table rows are, which page sections are folded and how the side panel sorts,
 * filters and whether it is collapsed.
 * Nothing here reaches the server; a restricted storage simply falls back to the defaults.
 */
import { useCallback, useEffect, useState, useSyncExternalStore } from "react";

type Store = Pick<Storage, "getItem" | "setItem" | "removeItem">;

function browserStore(): Store | null {
  try {
    return globalThis.localStorage ?? null;
  } catch {
    return null;
  }
}

function read(key: string, store: Store | null): unknown {
  try {
    return JSON.parse(store?.getItem(key) ?? "null");
  } catch {
    return null;
  }
}

function write(key: string, value: unknown, store: Store | null) {
  try {
    if (value == null) store?.removeItem(key);
    else store?.setItem(key, JSON.stringify(value));
  } catch {
    /* Optional convenience. */
  }
}

export const columnsKey = (table: string) => `iirp.columns.${table}`;
export const foldKey = (section: string) => `iirp.fold.${section}`;

/** Column id → shown, for the columns a reader changed; the rest follow the table's defaults. */
export type ColumnChoices = Record<string, boolean>;

export function readColumnChoices(table: string, store: Store | null = browserStore()): ColumnChoices {
  const value = read(columnsKey(table), store);
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  return Object.fromEntries(Object.entries(value).filter(([, shown]) => typeof shown === "boolean")) as ColumnChoices;
}

/**
 * Saves only the choices that differ from the defaults, so later defaults still apply to
 * untouched columns; a choice for a ``kept`` column (one whose default depends on the
 * width) is always saved.
 */
export function writeColumnChoices(
  table: string, choices: ColumnChoices, hiddenByDefault: readonly string[],
  store: Store | null = browserStore(), kept: readonly string[] = [],
) {
  const changed = Object.fromEntries(Object.entries(choices)
    .filter(([id, shown]) => kept.includes(id) || shown === hiddenByDefault.includes(id)));
  write(columnsKey(table), Object.keys(changed).length ? changed : null, store);
}

/** Visibility of every column: the reader's choice, else shown unless hidden by default. */
export function columnVisibility(ids: readonly string[], hiddenByDefault: readonly string[], choices: ColumnChoices) {
  return Object.fromEntries(ids.map((id) => [id, choices[id] ?? !hiddenByDefault.includes(id)])) as Record<string, boolean>;
}

/**
 * The visibility state of one table, remembered under its id. ``hiddenByDefault``
 * lists the columns that start in the column settings instead of the table; a choice
 * for a ``kept`` column is remembered even when it matches the current default.
 */
export function useColumnChoices(
  table: string, hiddenByDefault: readonly string[], kept: readonly string[] = [],
) {
  const [choices, setChoices] = useState<ColumnChoices>(() => readColumnChoices(table));
  useEffect(() => setChoices(readColumnChoices(table)), [table]);
  const defaults = hiddenByDefault.join(",");
  const keptIds = kept.join(",");
  const visible = useCallback(
    (id: string) => choices[id] ?? !defaults.split(",").includes(id),
    [choices, defaults],
  );
  const set = useCallback((id: string, shown: boolean) => {
    setChoices((current) => {
      const next = { ...current, [id]: shown };
      writeColumnChoices(table, next, defaults.split(","), undefined, keptIds.split(","));
      return next;
    });
  }, [table, defaults, keptIds]);
  const reset = useCallback(() => {
    writeColumnChoices(table, {}, []);
    setChoices({});
  }, [table]);
  const changed = Object.keys(choices).some((id) =>
    keptIds.split(",").includes(id) || choices[id] === defaults.split(",").includes(id));
  return { choices, visible, set, reset, changed };
}

export function readFold(section: string, fallback: boolean, store: Store | null = browserStore()) {
  const value = read(foldKey(section), store);
  return typeof value === "boolean" ? value : fallback;
}

export function writeFold(section: string, open: boolean, fallback: boolean, store: Store | null = browserStore()) {
  write(foldKey(section), open === fallback ? null : open, store);
}

/** Whether a foldable section is open, remembered under its id (``fallback`` when never changed). */
export function useFold(section: string, fallback: boolean) {
  const [open, setOpen] = useState(() => readFold(section, fallback));
  const toggle = useCallback((next?: boolean) => {
    setOpen((current) => {
      const value = next ?? !current;
      writeFold(section, value, fallback);
      return value;
    });
  }, [section, fallback]);
  return [open, toggle] as const;
}

/** The side panel's order: the reader's own (dragged) order, or today's change, highest first. */
export type RailSort = "custom" | "change";
export const railSortKey = "iirp.watchlist.sort";

export function readRailSort(store: Store | null = browserStore()): RailSort {
  return read(railSortKey, store) === "change" ? "change" : "custom";
}

export function writeRailSort(sort: RailSort, store: Store | null = browserStore()) {
  write(railSortKey, sort === "custom" ? null : sort, store);
}

export function useRailSort() {
  const [sort, setSort] = useState(() => readRailSort());
  const choose = useCallback((next: RailSort) => {
    writeRailSort(next);
    setSort(next);
  }, []);
  return [sort, choose] as const;
}

/** The side panel's sector filter: a sector id, or null for every watched stock. */
export const railSectorKey = "iirp.watchlist.sector";

export function readRailSector(store: Store | null = browserStore()): string | null {
  const value = read(railSectorKey, store);
  return typeof value === "string" && value ? value : null;
}

export function writeRailSector(sector: string | null, store: Store | null = browserStore()) {
  write(railSectorKey, sector, store);
}

export function useRailSector() {
  const [sector, setSector] = useState(() => readRailSector());
  const choose = useCallback((next: string | null) => {
    writeRailSector(next);
    setSector(next);
  }, []);
  return [sector, choose] as const;
}

export type Density = "compact" | "comfortable";

/** Row height of the lists with a preview: each list's own until the reader chooses one for all. */
export const listDensityKey = "iirp.list.density";
const listDensityListeners = new Set<() => void>();
// Read from storage once; a later choice replaces it.
let listDensity: { value: Density | null } | undefined;

export function readListDensity(store: Store | null = browserStore()): Density | null {
  const value = read(listDensityKey, store);
  return value === "compact" || value === "comfortable" ? value : null;
}

export function useListDensity() {
  const current = useSyncExternalStore((listener) => {
    listDensityListeners.add(listener);
    return () => void listDensityListeners.delete(listener);
  }, () => (listDensity ??= { value: readListDensity() }).value);
  const set = useCallback((next: Density) => {
    listDensity = { value: next };
    write(listDensityKey, next, browserStore());
    listDensityListeners.forEach((listener) => listener());
  }, []);
  return [current, set] as const;
}

/** Whether studies include today's unfinished session as a provisional bar (on unless turned off). */
export const includeTodayKey = "iirp.research.today";
const todayListeners = new Set<() => void>();

export function readIncludeToday(store: Store | null = browserStore()): boolean {
  return read(includeTodayKey, store) !== false;
}

export function useIncludeToday() {
  const value = useSyncExternalStore((listener) => {
    todayListeners.add(listener);
    return () => todayListeners.delete(listener);
  }, () => readIncludeToday());
  const set = useCallback((next: boolean) => {
    write(includeTodayKey, next ? null : false, browserStore());
    todayListeners.forEach((listener) => listener());
  }, []);
  return [value, set] as const;
}

/**
 * The watched stocks beside the page. In a wide window (``COMPACT`` does not hold) they are there
 * until the reader puts them away, which this browser remembers. In a compact one they are a
 * drawer over the page, closed until opened and never remembered.
 */
export const railCollapsedKey = "iirp.watchlist.collapsed";
/** As the style's ``compact`` variant (index.css). */
export const COMPACT = "(width < 1360px) or (pointer: coarse)";

export function readRailCollapsed(store: Store | null = browserStore()): boolean {
  return read(railCollapsedKey, store) === true;
}

export function writeRailCollapsed(collapsed: boolean, store: Store | null = browserStore()) {
  write(railCollapsedKey, collapsed, store);
}

const railListeners = new Set<() => void>();
// Read from storage once; a later choice replaces it.
let railAway: boolean | undefined;
let drawerOpen = false;

function subscribeRail(listener: () => void) {
  const query = window.matchMedia(COMPACT);
  // A window that grows or shrinks across the limit starts with the drawer closed.
  const changed = () => { drawerOpen = false; listener(); };
  railListeners.add(listener);
  query.addEventListener("change", changed);
  return () => {
    railListeners.delete(listener);
    query.removeEventListener("change", changed);
  };
}

export function setRailOpen(open: boolean) {
  if (window.matchMedia(COMPACT).matches) drawerOpen = open;
  else {
    railAway = !open;
    writeRailCollapsed(!open);
  }
  railListeners.forEach((listener) => listener());
}

/** ``open``: the watched stocks show; ``compact``: as a drawer over the page, not beside it. */
export function useRail() {
  const compact = useSyncExternalStore(subscribeRail, () => window.matchMedia(COMPACT).matches);
  const open = useSyncExternalStore(subscribeRail, () => window.matchMedia(COMPACT).matches
    ? drawerOpen : !(railAway ??= readRailCollapsed()));
  return { compact, open };
}

/**
 * Whether a key press toggles the side panel: "[" alone, not typed into a field, a text
 * area or an editable region.
 */
export function togglesRail(event: {
  key: string; altKey: boolean; ctrlKey: boolean; metaKey: boolean; shiftKey: boolean;
  isComposing?: boolean; defaultPrevented?: boolean; target: EventTarget | null;
}) {
  if (event.key !== "[" || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey
    || event.isComposing || event.defaultPrevented) return false;
  const target = event.target as { tagName?: string; isContentEditable?: boolean } | null;
  return !(target?.isContentEditable
    || ["INPUT", "TEXTAREA", "SELECT"].includes(target?.tagName ?? ""));
}

/** How the price chart of a stock's or an instrument's page is drawn: a line unless candles were chosen. */
export type ChartKind = "line" | "candles";
export const chartKindKey = "iirp.chart.kind";
const chartKindListeners = new Set<() => void>();
// Read from storage once; it also holds for this visit when the browser keeps no storage.
let chartKind: ChartKind | null = null;

export function readChartKind(store: Store | null = browserStore()): ChartKind {
  return read(chartKindKey, store) === "candles" ? "candles" : "line";
}

export function useChartKind() {
  const kind = useSyncExternalStore((listener) => {
    chartKindListeners.add(listener);
    return () => chartKindListeners.delete(listener);
  }, () => (chartKind ??= readChartKind()), (): ChartKind => "line");
  const set = useCallback((next: ChartKind) => {
    chartKind = next;
    write(chartKindKey, next === "line" ? null : next, browserStore());
    chartKindListeners.forEach((listener) => listener());
  }, []);
  return [kind, set] as const;
}
