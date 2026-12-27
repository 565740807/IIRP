/**
 * A number to sort a table by, undefined where there is none. A NaN would leave the whole column
 * in no order: every comparison with it is false.
 */
export function sortNumber(value: string | number | null | undefined) {
  const number = value == null || value === "" ? NaN : Number(value);
  return Number.isNaN(number) ? undefined : number;
}

/** For useReactTable's ``defaultColumn``: rows without a value stay last in either direction. */
export const MISSING_LAST = { sortUndefined: "last" } as const;
