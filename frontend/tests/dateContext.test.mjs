import assert from "node:assert/strict";
import { test } from "node:test";
import { buildSync } from "esbuild";
import { fileURLToPath } from "node:url";

const { outputFiles } = buildSync({
  stdin: {
    contents: `export { PriceSource } from "@/components/analysis/CacheTimes";
      export { TooltipProvider } from "@/components/ui/tooltip";
      export { SecFetch } from "@/components/entity/SecFetch";
      export { QueryClient, QueryClientProvider } from "@tanstack/react-query";
      export { initialize, setLanguage, default as i18n } from "@/i18n";
      export { createElement } from "react";
      export { renderToStaticMarkup } from "react-dom/server";`,
    resolveDir: fileURLToPath(new URL("../src", import.meta.url)), loader: "ts",
  },
  bundle: true, write: false, platform: "node", format: "esm",
  // Optional route registrations are discovered by Vite, outside this component test.
  define: { "import.meta.glob": "emptyModules", "import.meta.env.VITE_E2E_FEATURES": "undefined" },
  tsconfig: fileURLToPath(new URL("../tsconfig.json", import.meta.url)),
  banner: { js: `function emptyModules() { return {}; } import { createRequire } from "node:module"; const require = createRequire(${JSON.stringify(fileURLToPath(import.meta.url))});` },
});
const { PriceSource, TooltipProvider, SecFetch, QueryClient, QueryClientProvider, initialize, setLanguage, i18n, createElement: h, renderToStaticMarkup: render } =
  await import(`data:text/javascript;base64,${Buffer.from(outputFiles[0].text).toString("base64")}`);
await initialize();
await i18n.loadNamespaces(["analysis", "insider"]);

for (const language of ["en", "zh"]) {
  test(`${language}: source cutoff and SEC summaries follow the Eastern year on New Year's Day`, async (context) => {
    await setLanguage(language);
    // Midnight UTC is still the previous Eastern year; 05:00 UTC starts the new one.
    context.mock.timers.enable({ apis: ["Date"], now: new Date("2027-01-01T05:30:00Z") });
    for (const [day, expected] of [
      ["2026-12-31", language === "zh" ? "2026年12月31日" : "Dec 31, 2026"],
      ["2027-01-01", language === "zh" ? "1月1日" : "Jan 1"],
    ]) {
      for (const local of [false, true]) {
        const source = render(h(TooltipProvider, null, h(PriceSource, {
          sources: [{ symbol: "SYNTH", local, fetched_at: "2027-01-01T05:00:00Z", expires_at: "2027-01-02T05:00:00Z" }],
          expires: "2027-01-02T05:00:00Z", cutoff: day, refreshing: false,
        })));
        assert.ok(source.includes(i18n.t(local ? "ui.analysis.source.local" : "ui.analysis.source.cache", {
          day: expected, expires: language === "zh" ? "1月2日 0:00 美东" : "Jan 2 12:00 AM ET",
        })), source);
      }
      for (const kind of ["company", "person"]) for (const status of ["SUCCEEDED", "PARTIAL"]) {
        const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
        queryClient.setQueryData(["entity-fetch", kind, "42"], { fetch: {
          status, created_at: "2027-01-01T05:00:00Z", start_date: day,
        } });
        const summary = render(h(QueryClientProvider, { client: queryClient }, h(SecFetch, {
          kind, id: "42", name: "SYNTH", range: { mode: "months", months: 6 },
        })));
        const time = language === "zh" ? "1月1日 0:00 美东" : "Jan 1 12:00 AM ET";
        assert.ok(summary.includes(i18n.t(status === "SUCCEEDED" ? "ui.entity.fetch.done" : "ui.entity.fetch.partial", {
          time, start: expected,
        })), summary);
        queryClient.clear();
      }
    }
  });
}
