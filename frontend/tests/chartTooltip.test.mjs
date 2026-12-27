import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const { tooltipHtml, tipDate, testI18n } = await load("lib/chartTooltip.ts", true);
const palette = { up: "#005ccc", down: "#b24500", muted: "#666a71" };

test("one heading, one date line and toned value rows; text is escaped", () => {
  const html = tooltipHtml({ head: "A <b>", date: ["2025-01-02", "2025-01-31"], rows: [
    { label: "Up", value: "+1.0%", tone: ".01", swatch: "#111111", strong: true },
    { label: "Down", value: "−2.0%", tone: "-.02" },
    { label: "Flat", value: "0.0%", tone: "0" },
    { label: "N", value: "7" },
  ], notes: ["x & y"] }, palette);
  assert.match(html, /^<div style="font-weight:600">A &lt;b&gt;<\/div>/);
  assert.match(html, /→/);
  assert.match(html, /background:#111111/);
  assert.match(html, /color:#005ccc;font-weight:600;">\+1\.0%/);
  assert.match(html, /color:#b24500;">−2\.0%/);
  assert.doesNotMatch(html, /color:[^;]+;">0\.0%/);
  assert.match(html, /x &amp; y/);
  assert.doesNotMatch(tooltipHtml({ head: "h", date: [null, undefined] }, palette), /→/);
});

test("days print as dates and instants in US Eastern time with the zone", async () => {
  for (const language of ["en", "zh"]) {
    await testI18n.changeLanguage(language);
    assert.doesNotMatch(tipDate("2025-10-30"), new RegExp(testI18n.t("ui.time.et")));
    assert.match(tipDate("2025-10-30T20:05:00Z"), new RegExp(`4:05.*${testI18n.t("ui.time.et")}|16:05.*${testI18n.t("ui.time.et")}`));
  }
});
