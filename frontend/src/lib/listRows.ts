/** What decides whether a column of a list is on screen; `priority` 0 always is. */
export type Fitted = { id: string; min: number; priority: number };

/**
 * The columns that fit in `width`, in their own order. Columns come in by priority (then from the
 * left) until the next one does not fit, so a narrower list always shows a part of what a wider
 * one shows.
 */
export function fitColumns<C extends Fitted>(
  columns: readonly C[], width: number, gap: number,
): C[] {
  const order = [...columns].sort((a, b) => a.priority - b.priority);
  const kept = new Set<string>();
  let used = -gap;
  for (const column of order) {
    used += column.min + gap;
    if (column.priority > 0 && used > width) break;
    kept.add(column.id);
  }
  return columns.filter((column) => kept.has(column.id));
}

export type SortValue = string | number | null | undefined;
export type ListSort = { id: string; desc: boolean };

const missing = (value: SortValue) => value == null || value === "" || Number.isNaN(value);

/** The rows by a value, equal ones in the order they came; those without one last either way. */
export function sortRows<T>(rows: readonly T[], value: (row: T) => SortValue, desc: boolean,
  language?: string): T[] {
  const { compare } = new Intl.Collator(language, { numeric: true });
  const turn = desc ? -1 : 1;
  return rows.map((row) => ({ row, by: value(row) })).sort((a, b) => {
    if (missing(a.by) || missing(b.by)) return Number(missing(a.by)) - Number(missing(b.by));
    return turn * (typeof a.by === "number" && typeof b.by === "number"
      ? a.by - b.by : compare(String(a.by), String(b.by)));
  }).map(({ row }) => row);
}

/**
 * The sort after a click on a column's head: its first direction, then the other, then back to
 * `initial`, the order the list started with (null: the order the rows came in).
 */
export function nextSort(now: ListSort | null, id: string, first: "asc" | "desc",
  initial: ListSort | null): ListSort | null {
  const desc = first === "desc";
  if (now?.id !== id) return { id, desc };
  if (now.desc === desc) return { id, desc: !desc };
  return initial?.id === id ? { id, desc } : initial;
}

/** The row a key moves to from `current` (-1: none yet) among `count`; null for other keys. */
export function rowTarget(key: string, current: number, count: number, page: number): number | null {
  if (!count) return null;
  const within = (index: number) => Math.min(count - 1, Math.max(0, index));
  switch (key) {
    case "ArrowDown": return within(current + 1);
    case "ArrowUp": return within(current - 1);
    case "PageDown": return within(current + page);
    case "PageUp": return within(current - page);
    case "Home": return 0;
    case "End": return count - 1;
    default: return null;
  }
}

type Group<T> = { key: string; rows: T[]; foot: boolean };

/**
 * What a list draws, one id a line: its rows, and with groups their heads and feet between them.
 * The groups come in the order of `order`; a folded one is its head alone. `ids` are the rows on
 * the way of the arrow keys and `places` where each of them is.
 */
export function listLines<T>(rows: readonly T[], rowId: (row: T) => string, groups?: {
  of: (row: T) => string; order: readonly T[]; open: (key: string) => boolean; foot: boolean;
}) {
  const lines = {
    drawn: [] as string[], ids: [] as string[], rows: new Map<string, T>(),
    places: new Map<string, number>(), groups: new Map<string, Group<T>>(),
  };
  const add = (row: T) => {
    const id = rowId(row);
    lines.places.set(id, lines.ids.length);
    lines.rows.set(id, row);
    lines.ids.push(id);
    lines.drawn.push(id);
  };
  if (!groups) {
    rows.forEach(add);
    return lines;
  }
  const members = new Map<string, T[]>(groups.order.map((row) => [groups.of(row), []]));
  for (const row of rows) members.get(groups.of(row))?.push(row);
  const mark = (key: string, own: T[], foot: boolean) => {
    const id = `${foot ? "foot" : "head"}\t${key}`;
    lines.groups.set(id, { key, rows: own, foot });
    lines.drawn.push(id);
  };
  for (const [key, own] of members) {
    mark(key, own, false);
    if (!groups.open(key)) continue;
    own.forEach(add);
    if (groups.foot) mark(key, own, true);
  }
  return lines;
}
