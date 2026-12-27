import assert from "node:assert/strict";
import fs from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import { load } from "./load.mjs";

const read = (file) => fs.readFileSync(new URL(`../${file}`, import.meta.url), "utf8");
const script = /<script src="\/(assets\/start-\d+\.js)"><\/script>/.exec(read("index.html"))[1];

test("the script before the first paint and the module agree on every cached font", async () => {
  const font = await load("lib/font.ts");
  const display = read("../backend/iirp/display.py");
  assert.equal(/^FONTS = \((.*)\)$/m.exec(display)[1], font.FONTS.map((name) => `"${name}"`).join(", "));
  const styles = read("src/index.css");
  for (const saved of [null, ...font.FONTS, "comic"]) {
    const dataset = {};
    vm.runInNewContext(read(`public/${script}`), {
      localStorage: { getItem: (key) => (key === font.FONT_STORAGE ? saved : null) },
      document: { documentElement: { dataset, classList: { add() {} } } }, addEventListener() {}, matchMedia: () => ({}),
    });
    const chosen = font.FONTS.includes(saved) && saved !== "device";
    assert.equal(dataset.font, chosen ? saved : undefined, String(saved));
    if (chosen) assert.ok(styles.includes(`:root[data-font="${saved}"] {`), saved);
  }
});
