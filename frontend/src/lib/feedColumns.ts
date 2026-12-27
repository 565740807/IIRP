import type { ColumnChoices } from "@/lib/viewPrefs";

/**
 * How the home feed draws an insider's line and what is on it, by the list's width in widths of its
 * own letters (em), so that larger type counts too. From TABLE the parts stand in columns under a
 * head; narrower, who, what and how much are one line and the rest a smaller one under it. Shares
 * and the price comparison start hidden; the time of filing and the changes before and after
 * start shown, the changes only from WITH_WINDOWS. A reader's own choice always wins.
 */
export type FeedColumns = {
  shares: boolean; compare: boolean; filed: boolean; before: boolean; after: boolean;
  table: boolean;
};
export const FEED_HIDDEN = ["shares", "compare"] as const;
/** The parts whose default depends on the width. */
export const FITTED = ["filed", "before", "after"] as const;

// The name keeps this much; the table waits until it has room for the role beside it.
const NAME = 10;
const NAME_AND_ROLE = 18;
const GAP = 0.9;
export const FILED = 4.4;
export const WITH_WINDOWS = 34;

/** The parts of a line after the name, in em: what, (shares), how much, price then and now,
 * (before), (after), the day traded. */
function parts({ shares, compare, before, after }: FeedColumns) {
  return [7.5, ...(shares ? [4.6] : []), 6.2, compare ? 19 : 15.4, ...(before ? [4.8] : []),
    ...(after ? [4.8] : []), 5.4];
}

/** The columns of a line in the table, for its head too. */
export const lineColumns = (columns: FeedColumns) =>
  [`minmax(${NAME}em, 1fr)`, ...parts(columns).map((width) => `${width}em`)].join(" ");
export const COLUMN_GAP = `${GAP}em`;

/** The narrowest list that holds the table with these columns. */
export function tableWidth(columns: FeedColumns) {
  const widths = parts(columns);
  return (columns.filed ? FILED + GAP : 0) + NAME_AND_ROLE + widths.reduce((sum, width) => sum + width + GAP, 0);
}

/** What a list ``width`` em wide shows (null before it is measured). */
export function feedColumns(width: number | null, choices: ColumnChoices): FeedColumns {
  const windows = width == null || width >= WITH_WINDOWS;
  const columns: FeedColumns = {
    shares: choices.shares ?? false, compare: choices.compare ?? false, filed: choices.filed ?? true,
    before: choices.before ?? windows, after: choices.after ?? windows, table: false,
  };
  return { ...columns, table: width != null && width >= tableWidth(columns) };
}
