import assert from "node:assert/strict";
import { test } from "node:test";
import { buildSync } from "esbuild";
import { fileURLToPath } from "node:url";

const { outputFiles } = buildSync({
  stdin: {
    contents: [
      'export { SignedValue } from "@/components/ui/signed-value";',
      'export { TradeSide } from "@/components/ui/trade-side";',
      'export { Tag } from "@/components/ui/tag";',
      'export { FactList } from "@/components/ui/fact-list";',
      'export * from "@/components/ui/table";',
      'export { default as i18n, initialize } from "@/i18n";',
      'export { createElement } from "react";',
      'export { renderToStaticMarkup } from "react-dom/server";',
    ].join("\n"),
    resolveDir: fileURLToPath(new URL("../src", import.meta.url)), loader: "ts",
  },
  bundle: true, write: false, platform: "node", format: "esm",
  tsconfig: fileURLToPath(new URL("../tsconfig.json", import.meta.url)),
  loader: { ".json": "json" },
  banner: { js: `import { createRequire } from "node:module"; const require = createRequire(${JSON.stringify(fileURLToPath(import.meta.url))});` },
});
const m = await import(`data:text/javascript;base64,${Buffer.from(outputFiles[0].text).toString("base64")}`);
await m.initialize();
await m.i18n.changeLanguage("en");
const html = (component, props, ...children) =>
  m.renderToStaticMarkup(m.createElement(component, props, ...children));
const words = (markup) => markup.replace(/<[^>]+>/g, "");

test("a change prints its sign and takes the color of the sign it prints", () => {
  const up = html(m.SignedValue, { value: 0.58 });
  assert.equal(words(up), "+0.58%");
  assert.match(up, /text-up/);
  const down = html(m.SignedValue, { value: "-1250000", as: "money" });
  assert.equal(words(down), "−$1.25M");
  assert.match(down, /text-down/);
  assert.equal(words(html(m.SignedValue, { value: 0.0123, as: "ratio", digits: 2 })), "+1.23%");
  assert.equal(words(html(m.SignedValue, { value: -3, as: "number", digits: 0 })), "−3");
  assert.equal(words(html(m.SignedValue, { value: 0.58, digits: 1 })), "+0.6%");
  assert.equal(words(html(m.SignedValue, { value: null, digits: 1 })), "—");
});

test("a change that rounds to zero, a missing one and a plain one take no color", () => {
  for (const value of [0, 0.001, -0.001]) {
    const zero = html(m.SignedValue, { value });
    assert.equal(words(zero), "0.00%");
    assert.doesNotMatch(zero, /text-(up|down)/);
  }
  const missing = html(m.SignedValue, { value: null });
  assert.equal(words(missing), "—");
  assert.match(missing, /text-muted-foreground/);
  const plain = html(m.SignedValue, { value: 2, plain: true });
  assert.equal(words(plain), "+2.00%");
  assert.doesNotMatch(plain, /text-up/);
});

test("a trade's side reads without its color, also as the mark alone", () => {
  assert.equal(words(html(m.TradeSide, { side: "buy" })), "▲Buy");
  assert.equal(words(html(m.TradeSide, { side: "sell" }, "Sale to the issuer")), "▼Sale to the issuer");
  const mark = html(m.TradeSide, { side: "sell", markOnly: true });
  assert.match(mark, /<span class="sr-only">Sell<\/span>/);
  const neither = html(m.TradeSide, { side: null }, "Gift");
  assert.equal(words(neither), "Gift");
  assert.doesNotMatch(neither, /text-(up|down)/);
});

test("a fact without a value prints a dash, and zero stays zero", () => {
  const list = html(m.FactList, { facts: [
    { key: "a", label: "Float", value: null }, { key: "b", label: "Trades", value: 0 }] });
  assert.match(list, /<dt[^>]*>Float<\/dt><dd[^>]*>—<\/dd>/);
  assert.match(list, /<dt[^>]*>Trades<\/dt><dd[^>]*>0<\/dd>/);
});

test("a table is named, and its name cells head their rows", () => {
  const { createElement: h } = m;
  const table = html(m.Table, { label: "Returns" },
    h(m.TableHeader, null, h(m.TableRow, null,
      h(m.TableHead, { name: true }, "Period"), h(m.TableHead, { numeric: true }, "Average"))),
    h(m.TableBody, null, h(m.TableRow, { current: true },
      h(m.TableCell, { name: true }, "5 days"), h(m.TableCell, { numeric: true }, "1.2%"))));
  assert.match(table, /<table[^>]*aria-label="Returns"/);
  assert.match(table, /<th[^>]*scope="col"[^>]*>Period/);
  assert.match(table, /<th[^>]*scope="row"[^>]*>5 days/);
  assert.match(table, /<td[^>]*text-right[^>]*>1\.2%/);
  assert.match(table, /<tr[^>]*aria-current="true"/);
});

test("a tag keeps words of any length inside its place", () => {
  assert.match(html(m.Tag, { tone: "warn" }, "Delayed"), /text-warn[^>]*><span class="truncate" title="Delayed">Delayed/);
});
