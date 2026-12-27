import assert from "node:assert/strict";
import { test } from "node:test";
import { buildSync } from "esbuild";
import { fileURLToPath } from "node:url";

// One bundle, so the marks and the server renderer share a single React.
const { outputFiles } = buildSync({
  stdin: {
    contents: 'export * from "@/lib/resultExtensions"; export { createElement } from "react"; '
      + 'export { renderToStaticMarkup } from "react-dom/server"; '
      + 'export { StatTiles } from "@/components/ui/stat-tiles";',
    resolveDir: fileURLToPath(new URL("../src", import.meta.url)), loader: "ts",
  },
  bundle: true, write: false, platform: "node", format: "esm",
  tsconfig: fileURLToPath(new URL("../tsconfig.json", import.meta.url)),
  // The server renderer requires Node built-ins at run time.
  banner: { js: `import { createRequire } from "node:module"; const require = createRequire(${JSON.stringify(fileURLToPath(import.meta.url))});` },
});
const slots = await import(`data:text/javascript;base64,${Buffer.from(outputFiles[0].text).toString("base64")}`);
const {
  createElement: h, renderToStaticMarkup: render, ResultExtensions, ResultContribution, ResultSlot,
  StatTiles,
} = slots;

for (const kind of ["monthly", "interval", "events"]) {
  test(`empty contributions preserve ${kind} result markup`, () => {
    const analysis = kind === "events" ? { id: "a", tickers: [] } : { id: "a", results: [], params: { kind } };
    const original = h("section", null, h("p", null, "answer"));
    const extended = h(ResultExtensions, { sources: [], analysis },
      h("section", null, h(ResultSlot, { name: "header", symbol: "AAA" }), h("p", null, "answer"),
        h(ResultSlot, { name: "controls" }), h(ResultSlot, { name: "panel" })));
    assert.equal(render(extended), render(original));
  });
}

test("header contributions receive the focused ticker and keep their order", () => {
  const Header = ({ symbol }) => h("span", null, symbol);
  const first = ({ children }) => h(ResultContribution, { value: { header: Header } }, children);
  const second = ({ children }) => h(ResultContribution, { value: { header: () => h("b", null, "second") } }, children);
  assert.equal(render(h(ResultExtensions, { analysis: {}, sources: [first, second] },
    h(ResultSlot, { name: "header", symbol: "AAA" }))), "<span>AAA</span><b>second</b>");
});

test("headers receive the selected basis, displayed period and stable location callback", () => {
  let located;
  const Header = ({ basis, period, onLocate }) => {
    onLocate("interval:2024");
    return h("span", null, `${basis} ${period}`);
  };
  const source = ({ children }) => h(ResultContribution, { value: { header: Header } }, children);
  const slot = h(ResultSlot, {
    name: "header", symbol: "AAA", basis: "sector", period: "9", onLocate: id => { located = id; },
  });
  assert.equal(render(h(ResultExtensions, { analysis: {}, sources: [source] }, slot)),
    "<span>sector 9</span>");
  assert.equal(located, "interval:2024");
});

test("a key figures row whose header contributions render nothing takes no space", () => {
  const header = () => null;
  const source = ({ children }) => h(ResultContribution, { value: { header } }, children);
  for (const sources of [[], [source]]) {
    const row = render(h(ResultExtensions, { analysis: {}, sources },
      h(StatTiles, { items: [], extra: h(ResultSlot, { name: "header", symbol: "AAA" }) })));
    // An empty row is hidden, so the headline above it keeps no gap under it.
    assert.match(row, /^<div data-stat-tiles="" class="[^"]*\bempty:hidden\b[^"]*"><\/div>$/);
  }
});
