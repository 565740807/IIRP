import assert from "node:assert/strict";
import fs from "node:fs";
import { test } from "node:test";
import { load } from "./load.mjs";

const { THEME_NAMES, cn } = await load("lib/utils.ts");
const css = fs.readFileSync(new URL("../src/index.css", import.meta.url), "utf8");
const theme = css.slice(css.indexOf("@theme inline {"), css.indexOf("\n}\n", css.indexOf("@theme inline {")));
const declared = (prefix) => [...theme.matchAll(new RegExp(`^  --${prefix}-([\\w-]+):`, "gm"))]
  .map(([, name]) => name).filter((name) => !name.includes("--"));

test("cn knows every name that index.css adds to the theme", () => {
  assert.deepEqual(THEME_NAMES.text, declared("text"));
  assert.deepEqual(THEME_NAMES.spacing, declared("spacing"));
  assert.deepEqual(THEME_NAMES.ease, declared("ease"));
  assert.deepEqual(THEME_NAMES.duration, declared("transition-duration"));
  assert.deepEqual(THEME_NAMES.radius, declared("radius").filter((name) => !/^(sm|md|lg|xl)$/.test(name)));
});

test("a named size stays beside a color, and gives way to a later size", () => {
  assert.equal(cn("text-table text-up"), "text-table text-up");
  assert.equal(cn("text-table", "text-xs"), "text-xs");
  assert.equal(cn("h-8 rounded-lg px-2.5", "h-control rounded-control px-control-x"),
    "h-control rounded-control px-control-x");
  assert.equal(cn("duration-200", "duration-pop"), "duration-pop");
});

test("fingers get every size a mouse gets, none smaller", () => {
  const start = css.indexOf("  --control-h:");
  const [mouse, touch] = css.slice(start, css.indexOf("\n}\n", start)).split("@variant touch-input {")
    .map((part) => part.split("\n  }\n")[0]).map((part) => Object.fromEntries([...part.matchAll(/--([\w-]+): (\d+)px;/g)]
      .map(([, name, px]) => [name, Number(px)])));
  for (const [name, px] of Object.entries(touch)) assert.ok(px > mouse[name], `${name}: ${px}, ${mouse[name]}`);
  assert.equal(touch["control-h"], 44);
  assert.ok(touch["type-entry"] >= 16);
  assert.ok(Math.min(...Object.entries(mouse).filter(([name]) => name.startsWith("type-")).map(([, px]) => px)) >= 12);
});
