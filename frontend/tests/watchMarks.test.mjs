import assert from "node:assert/strict";
import { test } from "node:test";
import { buildSync } from "esbuild";
import { fileURLToPath } from "node:url";

const { outputFiles } = buildSync({
  stdin: { resolveDir: fileURLToPath(new URL("../src", import.meta.url)), loader: "tsx", contents: `
    import React from "react";
    import { renderToStaticMarkup } from "react-dom/server";
    import { MemoryRouter } from "react-router-dom";
    import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
    import { BOARD_KEY } from "./lib/watchlist";
    import { WatchlistSignalSources } from "./lib/watchlistSignals";
    import { useWatchMarks } from "./lib/watchMarks";
    /** What a page reads of the marks: the board's items as saved, the features' answers as given. */
    export function read({ items, sources = [], enabled = true, features = true, ticker }) {
      const client = new QueryClient();
      if (items) client.setQueryData(BOARD_KEY, { items, period: "closed" });
      const asked = [];
      const hooks = sources.map((answer) => (on, { tickers }) => { asked.push({ on, tickers }); return on ? answer : undefined; });
      let found;
      function Probe() {
        const { marks, find, settled } = useWatchMarks(enabled, features);
        const item = find(ticker);
        found = { settled, marks: item && marks(item) };
        return null;
      }
      renderToStaticMarkup(<QueryClientProvider client={client}><MemoryRouter>
        <WatchlistSignalSources.Provider value={hooks}><Probe /></WatchlistSignalSources.Provider>
      </MemoryRouter></QueryClientProvider>);
      client.clear();
      return { ...found, asked };
    }
  ` },
  bundle: true, write: false, platform: "node", format: "esm",
  tsconfig: fileURLToPath(new URL("../tsconfig.json", import.meta.url)),
  loader: { ".json": "json" },
  banner: { js: `import { createRequire } from "node:module"; const require = createRequire(${JSON.stringify(fileURLToPath(new URL("../package.json", import.meta.url)))});` },
});
const { read } = await import(`data:text/javascript;base64,${Buffer.from(outputFiles[0].text).toString("base64")}`);

const mark = (kind, at = "2026-12-21T15:00:00Z") => ({ kind, at, text: kind, anchor: "chart" });
const items = [{ ticker: "BRK-B", marks: [mark("insider")] }, { ticker: "DEMO", marks: [] }];
const kinds = (found) => found.marks.all.map((each) => each.kind);

test("a stock's marks are the board's and every feature's, in one order, whatever the code's form", () => {
  const found = read({ items, ticker: "BRK.B", sources: [[{ ...mark("current"), ticker: "BRK.B" }],
    [{ ...mark("news"), ticker: "BRK-B" }, { ...mark("news"), ticker: "DEMO" }]] });
  assert.deepEqual(kinds(found), ["news", "insider", "current"]);
  assert.equal(found.settled, true);
  assert.deepEqual(found.asked[0], { on: true, tickers: ["BRK-B", "DEMO"] });
});

test("a stock that is not watched has no marks to show", () => {
  assert.equal(read({ items, ticker: "OTHER" }).marks, undefined);
  assert.equal(read({ items, ticker: null }).marks, undefined);
});

test("the marks are settled only when the board and every feature have answered", () => {
  assert.equal(read({ ticker: "DEMO" }).settled, false);
  assert.equal(read({ items, ticker: "DEMO", sources: [[], undefined] }).settled, false);
  assert.equal(read({ items, ticker: "DEMO", sources: [[], []] }).settled, true);
  assert.equal(read({ items, ticker: "DEMO" }).settled, true);
  assert.equal(read({ items: [], ticker: "DEMO", sources: [undefined] }).settled, true);
});

test("the features are not asked while the reader leaves them out or reads nothing", () => {
  const left = read({ items, ticker: "DEMO", sources: [[]], features: false });
  assert.equal(left.asked[0].on, false);
  assert.equal(left.settled, false);
  assert.equal(read({ items, ticker: "DEMO", sources: [[]], enabled: false }).asked[0].on, false);
});
