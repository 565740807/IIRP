import assert from "node:assert/strict";
import { test } from "node:test";
import { buildSync } from "esbuild";
import { fileURLToPath } from "node:url";

const { outputFiles } = buildSync({
  stdin: {
    contents: 'export { localize, tm, setLanguage, locale, initialize, prepareMessages } from "./i18n";',
    resolveDir: fileURLToPath(new URL("../src", import.meta.url)),
    loader: "ts",
  },
  bundle: true, write: false, platform: "node", format: "esm",
});
const { localize, tm, setLanguage, locale, initialize, prepareMessages } = await import(`data:text/javascript;base64,${Buffer.from(outputFiles[0].text).toString("base64")}`);
await initialize();

const msg = (code, params = {}) => JSON.stringify({ code, params });

test("English is the default language, with the same messages and list formatters", async () => {
  await prepareMessages([msg("events.set_title.earnings_more"), msg("maintenance.backup_capacity")]);
  assert.equal(locale(), "en-US");
  assert.equal(tm(msg("stage.waiting_channel", { source: "Yahoo", stage: msg("stage.market_history") })),
    "Waiting for the Yahoo channel · Filling daily price history");
  assert.equal(tm(msg("events.set_title.earnings_more", { tickers: ["AAPL", "MSFT", "NVDA"], first: "2018", last: "2026" })),
    "AAPL, MSFT, NVDA and more · earnings 2018–2026");
  assert.ok(tm(msg("http.paste_too_large", { size: 1234567, limit: 524288 })).startsWith("This request is at least 1,234,567 bytes"));
  assert.equal(tm(msg("http.request_too_large", { size: 30022, limit: 16384 })),
    "This request is at least 30,022 bytes, over this endpoint's limit of 16,384 bytes; it was not processed.");
  assert.ok(tm(msg("maintenance.backup_capacity", { required_bytes: 53687091200, reserve_bytes: 21474836480,
    free_bytes: 1288490188 })).startsWith("The backup or restore needs 50 GB plus 20 GB kept free; only 1.2 GB is available."));
});

test("messages render the current Chinese text, nested and with list formatters", async () => {
  await setLanguage("zh");
  assert.equal(tm(msg("stage.waiting_channel", { source: "Yahoo", stage: msg("stage.market_history") })),
    "等待 Yahoo 通道 · 补齐历史日线");
  assert.equal(tm(msg("events.set_title.earnings_more", { tickers: ["AAPL", "MSFT", "NVDA"], first: "2018", last: "2026" })),
    "AAPL、MSFT、NVDA 等 · 财报 2018—2026");
  assert.equal(tm(msg("common.items", { items: [msg("market.bar.dated", { day: "2026-01-02", reason: msg("market.bar.jump") }), "旧文字"] })),
    "2026-01-02：相邻交易日收盘变化达到 50%，保留原值待核对；旧文字");
  assert.ok(tm(msg("http.paste_too_large", { size: 1234567, limit: 524288 }))
    .startsWith("本次请求至少 1,234,567 字节，当前接口最多 524,288 字节"));
  assert.ok(tm(msg("maintenance.backup_capacity", { required_bytes: 53687091200, reserve_bytes: 21474836480,
    free_bytes: 1288490188 })).startsWith("备份或恢复需要 50 GB 临时空间，另保留 20 GB；当前可用 1.2 GB。"));
  assert.equal(tm(msg("http.request_too_large", { size: 30022, limit: 16384 })),
    "本次请求至少 30,022 字节，超过此接口的上限 16,384 字节，没有处理。");
  assert.equal(tm({ code: "job.not_found", params: {} }), "任务不存在。");
});

test("responses are localized in place; data with a code field and old text stay", async () => {
  await setLanguage("zh");
  const response = {
    title: msg("batch.title.sec_latest"),
    rows: [{ code: "P", kind: msg("insider.kind.derivative", { kind: msg("insider.action.grant_or_award") }) }],
    error: "升级前写入的中文原文",
    value: 3,
  };
  assert.deepEqual(localize(response), {
    title: "更新最新 Insider",
    rows: [{ code: "P", kind: "衍生品 · 授予或奖励" }],
    error: "升级前写入的中文原文",
    value: 3,
  });
});

test("legacy Chinese message recognition survives loading only the English dictionary", async () => {
  await setLanguage("en");
  await prepareMessages("补齐历史日线");
  assert.equal(tm("补齐历史日线"), "Filling daily price history");
  await prepareMessages("AAPL · 财报 2018—2026");
  assert.equal(tm("AAPL · 财报 2018—2026"), "AAPL · earnings 2018–2026");
  assert.equal(tm("等待 Yahoo 通道 · 补齐历史日线"), "Waiting for the Yahoo channel · Filling daily price history");
});

test("watchlist marks render amounts, percents and days the server gave", async (t) => {
  // Dates name their year only outside the current one.
  t.mock.timers.enable({ apis: ["Date"], now: new Date("2026-10-28T12:00:00Z") });
  const sides = [msg("watchlist.mark.insider.bought_unpriced"), msg("watchlist.mark.insider.sold", { amount: "14430000.00" })];
  const insider = msg("watchlist.mark.insider", { count: 3, sides, at: "2026-10-27T20:05:00+00:00" });
  const move = msg("watchlist.mark.move", { session: msg("watchlist.mark.session.post"), change: "-5.58", threshold: "5" });
  const expected = msg("watchlist.mark.earnings_expected", { day: "2026-10-30", eps: msg("watchlist.mark.eps", { value: 3 }) });
  await setLanguage("en");
  assert.equal(tm(insider), "New Insider trades: 3 filings, bought, sold $14.4M (accepted Oct 27, 4:05 PM ET)");
  assert.equal(tm(move), "After hours −5.58% (threshold ±5%, change it in Settings)");
  assert.equal(tm(expected), "Earnings expected Oct 30; EPS estimate 3");
  await setLanguage("zh");
  assert.equal(tm(insider), "新的 Insider 交易：3 份申报，买入、卖出 $1,443万（10月27日 16:05 美东 接收）");
  assert.equal(tm(move), "盘后 −5.58%（阈值 ±5%，可在设置里改）");
  await setLanguage("en");
});
