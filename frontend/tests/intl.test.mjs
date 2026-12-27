import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const { dateFormat, numberFormat } = await load("lib/intl.ts");

test("a formatter is made once for each language and options", () => {
  const two = { maximumFractionDigits: 2 };
  assert.equal(numberFormat("en-US", two), numberFormat("en-US", { maximumFractionDigits: 2 }));
  assert.notEqual(numberFormat("en-US", two), numberFormat("zh-CN", two));
  assert.notEqual(numberFormat("en-US", two), numberFormat("en-US", { maximumFractionDigits: 1 }));
  assert.equal(numberFormat("en-US", two).format(1234.567), "1,234.57");
  const day = new Date(Date.UTC(2026, 0, 2));
  const inZone = (timeZone) => dateFormat("en-CA", { timeZone }).format(day);
  assert.equal(inZone("UTC"), "2026-01-02");
  assert.equal(inZone("America/New_York"), "2026-01-01");
});
