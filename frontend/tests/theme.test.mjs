import assert from "node:assert/strict";
import fs from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import { load } from "./load.mjs";

const read = (file) => fs.readFileSync(new URL(`../${file}`, import.meta.url), "utf8");
const html = read("index.html");
const script = /<script src="\/(assets\/start-\d+\.js)"><\/script>/.exec(html)[1];

/** A page with a cached choice and a system: enough of a browser for the theme. */
function browser(saved, systemDark) {
  const classes = new Set();
  const color = { content: "" };
  const changed = new Set();
  const media = { matches: systemDark, addEventListener: (_, listener) => changed.add(listener) };
  const store = new Map(saved == null ? [] : [["iirp.theme", saved]]);
  return {
    classes, color, store,
    system(next) { media.matches = next; changed.forEach((listener) => listener()); },
    globals: {
      addEventListener: () => undefined,
      localStorage: { getItem: (key) => store.get(key) ?? null, setItem: (key, value) => store.set(key, value) },
      matchMedia: () => media,
      document: {
        documentElement: { classList: {
          add: (name) => classes.add(name),
          remove: (name) => classes.delete(name),
          contains: (name) => classes.has(name),
          toggle: (name, on) => { if (on) classes.add(name); else classes.delete(name); } } },
        querySelector: () => ({ setAttribute: (_, value) => { color.content = value; } }),
      },
    },
  };
}

const CASES = [[null, true, false], ["light", true, false], ["dark", false, true], ["system", true, true],
  ["system", false, false], ["sepia", true, false]];

test("the script before the first paint and the module agree on every cached choice", async () => {
  const theme = await load("lib/theme.ts");
  for (const [saved, system, expected] of CASES) {
    const page = browser(saved, system);
    vm.runInNewContext(read(`public/${script}`), page.globals);
    assert.equal(page.classes.has("dark"), expected, `script: ${saved}, system dark ${system}`);
  }
  // The module keeps its choice for the life of the page: one page for it.
  const page = browser("system", true);
  Object.assign(globalThis, page.globals, { window: page.globals });
  theme.initTheme();
  assert.ok(theme.isDark() && page.classes.has("dark"));
  assert.equal(page.color.content, theme.THEME_COLOR.dark);
  const seen = [];
  theme.onTheme(() => seen.push(theme.isDark()));
  page.system(false);
  page.system(true);
  theme.setTheme("dark");
  page.system(false);
  assert.deepEqual(seen, [false, true], "a chosen theme does not follow the system");
  theme.setTheme("light");
  assert.deepEqual([page.classes.has("dark"), page.store.get("iirp.theme"), page.color.content],
    [false, "light", theme.THEME_COLOR.light]);
  assert.ok(html.includes(`<meta name="theme-color" content="${theme.THEME_COLOR.light}" />`));
});

test("a picture is drawn light on a dark page, which is dark again after it, also when it fails", async () => {
  const theme = await load("lib/theme.ts");
  const page = browser("dark", false);
  Object.assign(globalThis, page.globals, { window: page.globals });
  theme.setTheme("light");
  assert.equal(theme.inLight(() => theme.isDark(), () => assert.fail("nothing to settle")), false);
  theme.setTheme("dark");
  let settled = 0;
  assert.equal(theme.inLight(() => theme.isDark(), () => { settled += 1; }), false);
  assert.throws(() => theme.inLight(() => { throw new Error("no picture"); }, () => { settled += 1; }));
  assert.deepEqual([theme.isDark(), page.classes.has("dark"), settled], [true, true, 4]);
});
