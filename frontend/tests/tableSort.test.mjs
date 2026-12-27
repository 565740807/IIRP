import assert from "node:assert/strict";
import test from "node:test";
import { createTable, getCoreRowModel, getSortedRowModel } from "@tanstack/table-core";
import { load } from "./load.mjs";

const { MISSING_LAST, sortNumber } = await load("lib/tableSort");

/** The values as the tables order them. */
function sorted(values, desc) {
  const table = createTable({
    data: values.map((value) => ({ value })),
    columns: [{ id: "value", accessorFn: (row) => sortNumber(row.value) }],
    defaultColumn: MISSING_LAST,
    state: { sorting: [{ id: "value", desc }], columnPinning: {} },
    onStateChange: () => undefined, renderFallbackValue: null,
    getCoreRowModel: getCoreRowModel(), getSortedRowModel: getSortedRowModel(),
  });
  return table.getSortedRowModel().rows.map((row) => row.original.value);
}

const VALUES = ["5", null, "10", "1", undefined, "7", "-3", "", "12", "2", "9", null, "4", "-8", "6"];

test("a column with missing values is still in order, the missing ones last both ways", () => {
  const present = (list) => list.slice(0, 11).map(Number);
  assert.deepEqual(present(sorted(VALUES, true)), [12, 10, 9, 7, 6, 5, 4, 2, 1, -3, -8]);
  assert.deepEqual(present(sorted(VALUES, false)), [-8, -3, 1, 2, 4, 5, 6, 7, 9, 10, 12]);
  for (const desc of [true, false]) assert.ok(sorted(VALUES, desc).slice(11).every((value) => !value));
});

test("zero is a value and text that is no number is missing", () => {
  assert.equal(sortNumber("0"), 0);
  assert.equal(sortNumber(-0.5), -0.5);
  for (const missing of [null, undefined, "", "n/a", NaN]) assert.equal(sortNumber(missing), undefined);
});
