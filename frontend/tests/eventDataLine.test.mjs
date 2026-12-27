import assert from "node:assert/strict";
import { test } from "node:test";
import { buildSync } from "esbuild";
import { fileURLToPath } from "node:url";

const { outputFiles } = buildSync({
  stdin: {
    contents: `export { EventSource } from "@/components/events/EventPageParts";
      export { TooltipProvider } from "@/components/ui/tooltip";
      export { initialize, default as i18n } from "@/i18n";
      export { createElement } from "react";
      export { renderToStaticMarkup } from "react-dom/server";`,
    resolveDir: fileURLToPath(new URL("../src", import.meta.url)), loader: "ts",
  },
  bundle: true, write: false, platform: "node", format: "esm",
  // Vite discovers optional routes outside this component test.
  define: { "import.meta.glob": "emptyModules", "import.meta.env.VITE_E2E_FEATURES": "undefined" },
  tsconfig: fileURLToPath(new URL("../tsconfig.json", import.meta.url)),
  banner: { js: `function emptyModules() { return {}; }
    import { createRequire } from "node:module";
    const require = createRequire(${JSON.stringify(fileURLToPath(import.meta.url))});` },
});
const bundle = Buffer.from(outputFiles[0].text).toString("base64");
const { EventSource, TooltipProvider, initialize, i18n,
  createElement: h, renderToStaticMarkup: render } =
  await import(`data:text/javascript;base64,${bundle}`);
await initialize();
await i18n.loadNamespaces(["analysis", "events"]);

for (const language of ["en", "zh"]) {
  test(`expired events show the refetch notice only during a refresh in ${language}`, async () => {
    await i18n.changeLanguage(language);
    const notice = i18n.t("ui.analysis.expired_refetching");
    assert.notEqual(notice, "ui.analysis.expired_refetching");
    const source = { symbol: "SYNTH", local: true,
      fetched_at: "2026-10-08T22:00:00Z", expires_at: "2026-10-09T22:00:00Z" };
    for (const sources of [[], [source]]) {
      const analysis = {
        id: "expired-event", status: "CANCELLED", cutoff_date: "2026-10-08", tickers: [],
        freshness: { expired: true, sources, price_expires_at: source.expires_at, note: null },
      };
      const line = (refreshing) => render(h(TooltipProvider, null,
        h(EventSource, { analysis, refreshing })));
      assert.ok(!line(false).includes(notice), "Stopped analyses must not claim to refetch");
      assert.equal(line(false).includes("data-source-line"), sources.length > 0);
      assert.ok(line(true).includes(notice), "A pending refresh must show the refetch notice");
      assert.ok(!line(false).includes(notice), "The notice must disappear after refreshing");
    }
  });
}
