import assert from "node:assert/strict";
import { test } from "node:test";
import { buildSync } from "esbuild";
import { fileURLToPath } from "node:url";

const { outputFiles } = buildSync({
  stdin: {
    contents: 'export { PriceSource } from "@/components/analysis/CacheTimes"; export { WindowCell } from "@/components/insider/WindowCell"; export { TooltipProvider } from "@/components/ui/tooltip"; export { initialize, default as i18n } from "@/i18n"; export { createElement } from "react"; export { renderToStaticMarkup } from "react-dom/server";',
    resolveDir: fileURLToPath(new URL("../src", import.meta.url)), loader: "ts",
  },
  bundle: true, write: false, platform: "node", format: "esm",
  tsconfig: fileURLToPath(new URL("../tsconfig.json", import.meta.url)),
  banner: { js: `import { createRequire } from "node:module"; const require = createRequire(${JSON.stringify(fileURLToPath(import.meta.url))});` },
});
const { createElement: h, renderToStaticMarkup: render, PriceSource, WindowCell, TooltipProvider, initialize, i18n } =
  await import(`data:text/javascript;base64,${Buffer.from(outputFiles[0].text).toString("base64")}`);
await initialize();
await i18n.loadNamespaces(["analysis", "insider"]);

for (const language of ["en", "zh"]) {
  test(`daily update explains the frozen close and waiting windows in ${language}`, async () => {
    await i18n.changeLanguage(language);
    const source = render(h(TooltipProvider, null, h(PriceSource, {
      sources: [{ symbol: "SYNTH", local: true, fetched_at: "2026-10-08T22:00:00Z", expires_at: "2026-10-10T22:00:00Z" }],
      cutoff: "2026-10-08", refreshing: false,
      note: JSON.stringify({ code: "freshness.daily_update_pending", params: { day: "2026-10-09" } }),
    })));
    assert.match(source, /2026-10-09/);
    assert.match(source, language === "en" ? /after the daily update/ : /每日更新后补上/);
    assert.doesNotMatch(source, /freshness\.daily_update_pending/);
    const cell = render(h(TooltipProvider, null, h(WindowCell, {
      change: { status: "daily_update_pending", start_date: "2026-10-08", end_date: "2026-10-09" },
      ticker: { status: "ready" }, side: "after", n: 1,
    })));
    assert.match(cell, language === "en" ? /Awaiting daily update/ : /待每日更新/);
  });
}

for (const language of ["en", "zh"]) {
  test(`a close not final yet says when its daily bar is saved in ${language}`, async () => {
    await i18n.changeLanguage(language);
    const source = render(h(TooltipProvider, null, h(PriceSource, {
      sources: [], cutoff: "2026-10-08", refreshing: false,
      note: JSON.stringify({ code: "freshness.close_settling", params: { day: "2026-10-09", time: "16:30" } }),
    })));
    assert.match(source, /2026-10-09/);
    assert.match(source, /16:30/);
    assert.match(source, language === "en" ? /closing bar is final/ : /收盘价确认后保存/);
    assert.doesNotMatch(source, /freshness\.close_settling/);
  });
}

for (const language of ["en", "zh"]) {
  test(`empty sources never claim a cache or deletion time in ${language}`, async () => {
    await i18n.changeLanguage(language);
    assert.equal(render(h(PriceSource, { sources: [], refreshing: false })), "");
    const note = JSON.stringify({ code: "freshness.daily_update_pending",
      params: { day: "2026-10-09" } });
    const html = render(h(TooltipProvider, null,
      h(PriceSource, { sources: [], refreshing: false, note })));
    const shown = html.replace(/<[^>]*>/g, "");
    assert.match(shown, /2026-10-09/);
    assert.doesNotMatch(shown, /24|—/);
  });

  test(`recomputing prices makes no claim about the changed input in ${language}`, async () => {
    await i18n.changeLanguage(language);
    const html = render(h(TooltipProvider, null,
      h(PriceSource, { sources: [], refreshing: false, recomputing: true })));
    const shown = html.replace(/<[^>]*>/g, "");
    assert.match(shown, language === "en" ? /Recomputing with updated prices/ : /更新后的价格重新计算/);
    assert.doesNotMatch(shown, /sector|板块|24|deleted|删除/);
  });
}
