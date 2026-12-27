import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const watchlist = await load("lib/watchlist.ts");

const list = (...tickers) => ({
  items: tickers.map((ticker) => ({ ticker, name: null, issuer_id: null, local: true, added_at: "2026-10-01T00:00:00Z" })),
  limit: 500, acknowledged_at: null,
});

test("an added code shows at once, at the end as the server keeps it, and only once", () => {
  const added = watchlist.withCode(list("TSM", "AAPL"), "NVDA", true);
  assert.deepEqual(added.items.map((item) => item.ticker), ["TSM", "AAPL", "NVDA"]);
  assert.deepEqual(watchlist.withCode(added, "NVDA", true).items.map((item) => item.ticker),
    ["TSM", "AAPL", "NVDA"]);
  // An entry already there keeps its own fields (the day it was added).
  assert.equal(watchlist.withCode(list("AAPL"), "AAPL", true).items[0].added_at, "2026-10-01T00:00:00Z");
});

test("a removed code leaves at once", () => {
  assert.deepEqual(watchlist.withCode(list("AAPL", "NVDA"), "AAPL", false).items.map((item) => item.ticker), ["NVDA"]);
});

test("a new order shows at once; codes it does not name keep their place after it", () => {
  const tickers = (items) => items.map((item) => item.ticker);
  assert.deepEqual(
    tickers(watchlist.inOrder(list("AAPL", "MSFT", "NVDA").items, ["NVDA", "AAPL", "MSFT"])),
    ["NVDA", "AAPL", "MSFT"]);
  assert.deepEqual(
    tickers(watchlist.inOrder(list("AAPL", "MSFT", "NVDA", "TSM").items, ["MSFT", "AAPL"])),
    ["MSFT", "AAPL", "NVDA", "TSM"]);
});

test("by change: the server's numbers, highest first; ties keep list order, no price last", () => {
  const row = (ticker, change) => ({ ticker, quote: { change } });
  const sorted = watchlist.byChange([row("A", "-0.01"), row("B", null), row("C", "0.0231"),
    row("D", "-0.01"), row("E", "0.000000"), row("F", "-0.1250")]);
  assert.deepEqual(sorted.map((item) => item.ticker), ["C", "E", "A", "D", "F", "B"]);
});

test("by change overnight: a trade's change where there is one, today's change otherwise", () => {
  const trade = (change, price = "100") => ({ state: "trade", price, change });
  const row = (ticker, change, overnight = null) => ({ ticker, quote: { change }, overnight });
  const rows = [row("A", "0.05", { state: "none", price: null, change: null }),
    row("B", "-0.03", trade("0.04")), row("C", "0.01", trade("-0.02")), row("D", "0.02"),
    row("E", "0.09", trade(null)), row("F", "0.03", { state: "hidden", price: null, change: null })];
  const tickers = (items) => items.map((item) => item.ticker);
  assert.deepEqual(tickers(watchlist.byChange(rows, "overnight")), ["A", "B", "F", "D", "C", "E"]);
  assert.deepEqual(rows.map((item) => watchlist.rowChange(item, "overnight")),
    ["0.05", "0.04", "-0.02", "0.02", null, "0.03"]);
  // Without a trade on the night, and at other times, today's change as before.
  const plain = rows.map((item) => ({ ...item, overnight: { state: "none", price: null, change: null } }));
  assert.deepEqual(tickers(watchlist.byChange(plain, "overnight")), ["E", "A", "F", "D", "C", "B"]);
  assert.deepEqual(tickers(watchlist.byChange(rows, "post")), ["E", "A", "F", "D", "C", "B"]);
  assert.deepEqual(tickers(watchlist.byChange(rows)), ["E", "A", "F", "D", "C", "B"]);
});

const sectorRow = (ticker, id) => ({ ticker, sector: { id,
  name_key: id === "other" ? "ui.watchlist.rail.sector.other" : `ui.sectors.name.${id}` } });
const ROWS = [sectorRow("AAPL", "information_technology"), sectorRow("MSFT", "information_technology"),
  sectorRow("ZZZQ", "other"), sectorRow("GOOGL", "communication_services"),
  sectorRow("AMZN", "consumer_discretionary"), sectorRow("NVDA", "information_technology"),
  sectorRow("META", "communication_services"), sectorRow("TSLA", "consumer_discretionary")];

test("sectors among the watched stocks: most first, ties as first listed, other last", () => {
  assert.deepEqual(watchlist.sectorCounts(ROWS).map((sector) => [sector.id, sector.count]), [
    ["information_technology", 3], ["communication_services", 2], ["consumer_discretionary", 2],
    ["other", 1]]);
  assert.equal(watchlist.sectorCounts(ROWS)[0].name_key, "ui.sectors.name.information_technology");
  assert.deepEqual(watchlist.sectorCounts([]), []);
});

test("a sector filter shows its rows in list order; null shows every row", () => {
  const tickers = (items) => items.map((item) => item.ticker);
  assert.deepEqual(tickers(watchlist.inSector(ROWS, "communication_services")), ["GOOGL", "META"]);
  assert.deepEqual(tickers(watchlist.inSector(ROWS, null)), tickers(ROWS));
  assert.deepEqual(watchlist.inSector(ROWS, "energy"), []);
});

test("moving shown rows keeps every hidden code in its own place", () => {
  const all = ROWS.map((row) => row.ticker);
  // Technology shown (AAPL, MSFT, NVDA): NVDA moved to the top.
  assert.deepEqual(watchlist.withShownOrder(all, ["NVDA", "AAPL", "MSFT"]),
    ["NVDA", "AAPL", "ZZZQ", "GOOGL", "AMZN", "MSFT", "META", "TSLA"]);
  // Communication services shown: META before GOOGL.
  assert.deepEqual(watchlist.withShownOrder(all, ["META", "GOOGL"]),
    ["AAPL", "MSFT", "ZZZQ", "META", "AMZN", "NVDA", "GOOGL", "TSLA"]);
  // Every row shown: the order as moved.
  assert.deepEqual(watchlist.withShownOrder(["A", "B", "C"], ["C", "A", "B"]), ["C", "A", "B"]);
});

test("the day a code was added is the US Eastern day", () => {
  assert.equal(watchlist.etDay("2026-10-12T03:00:00Z"), "2026-10-11");
  assert.equal(watchlist.etDay("2026-10-12T15:00:00Z"), "2026-10-12");
});

const signals = await load("lib/watchlistSignals.ts");
const mark = (kind, at = "2026-10-27T20:00:00Z", anchor = "chart") => ({ kind, at, anchor, text: kind });
const kinds = (marks) => marks.map((item) => item.kind);

// Kinds an optional feature would register, one before and two after the Insider mark.
signals.registerMarkKinds([{ kind: "alarm", rank: 80, icon: "A" }, { kind: "bell", rank: 60, icon: "B" },
  { kind: "early", rank: 35, icon: "E" }]);

test("a row's marks: big move, earnings, news, person, Insider, the features' own by rank; three icons, the rest in the hover", () => {
  const board = [mark("insider", "2026-10-27T20:00:00Z", "insider"), mark("earnings"), mark("move")];
  const extra = [
    { ...mark("current", "2026-10-26T22:00:00Z"), ticker: "AAPL" },
    { ...mark("alarm", "2026-10-26T22:00:00Z"), ticker: "AAPL" },
    { ...mark("news", "2026-10-26T21:00:00Z"), ticker: "AAPL" },
    { ...mark("person", "2026-10-27T21:00:00Z", "insider"), ticker: "AAPL" },
    { ...mark("bell", "2026-10-27T22:00:00Z"), ticker: "AAPL" },
    { ...mark("early", "2026-10-27T22:00:00Z"), ticker: "AAPL" },
  ];
  assert.deepEqual(kinds(signals.rowMarks(board, extra).all), ["move", "earnings", "news", "early",
    "person", "insider", "bell", "alarm", "current"]);
  assert.deepEqual(kinds(signals.rowMarks(board, extra.slice(1)).shown), ["move", "earnings", "news"]);
  assert.equal(signals.SHOWN_MARKS, 3);
  // Two of one kind: the newer first.
  const two = signals.rowMarks([], [{ ...mark("bell", "2026-10-20T00:00:00Z"), ticker: "A" },
    { ...mark("bell", "2026-10-21T00:00:00Z"), ticker: "A" }]);
  assert.deepEqual(two.all.map((item) => item.at), ["2026-10-21T00:00:00Z", "2026-10-20T00:00:00Z"]);
});

test("a feature's kind brings its icon; a kind registered twice or the application's own is refused", () => {
  assert.equal(signals.markIcon("bell"), "B");
  assert.equal(signals.markIcon("move"), undefined);
  for (const kind of ["bell", "insider"]) {
    assert.throws(() => signals.registerMarkKinds([{ kind, rank: 1, icon: null }]),
      new RegExp(`registration_conflict:markKind:${kind}`));
  }
});

test("without an optional feature a row has the board's marks only, and none means no icons", () => {
  const { shown, all } = signals.rowMarks([mark("insider"), mark("move")]);
  assert.deepEqual(kinds(shown), ["move", "insider"]);
  assert.deepEqual(kinds(all), ["move", "insider"]);
  assert.deepEqual(signals.rowMarks([]), { shown: [], all: [] });
});

test("the features' marks go to their codes as the watchlist compares them", () => {
  const codes = signals.signalsByCode([{ ...mark("bell"), ticker: "brk.b" },
    { ...mark("alarm"), ticker: "AAPL" }, { ...mark("person"), ticker: "BRK-B" }]);
  assert.deepEqual(kinds(codes.get("BRK-B")), ["bell", "person"]);
  assert.deepEqual(kinds(codes.get("AAPL")), ["alarm"]);
});

test("a mark opens the company page at its block; a stock without one opens its home", () => {
  const company = { ticker: "AAPL", issuer_id: "0000320193" };
  assert.equal(signals.markHref(company, "insider"), "/companies/0000320193#insider");
  assert.equal(signals.markHref(company, "earnings"), "/companies/0000320193#earnings");
  assert.equal(signals.stockHref(company), "/companies/0000320193");
  const code = { ticker: "BRK-B", issuer_id: null };
  assert.equal(signals.markHref(code, "chart"), "/market/BRK-B");
});

test("a company page marks its stock seen only once its own read succeeded", () => {
  const data = { as_of: "2026-10-09T15:00:00+00:00", status: "READY" };
  assert.equal(watchlist.seenTime({ data }), "2026-10-09T15:00:00+00:00");
  // Still loading, a failed read, or the previous page's data shown meanwhile: nothing.
  assert.equal(watchlist.seenTime({}), null);
  assert.equal(watchlist.seenTime({ data, error: new Error("failed") }), null);
  assert.equal(watchlist.seenTime({ data, placeholder: true }), null);
  // Nothing saved for the company yet, or no read time.
  assert.equal(watchlist.seenTime({ data: { ...data, status: "NOT_FETCHED" } }), null);
  assert.equal(watchlist.seenTime({ data: { as_of: null } }), null);
});

test("a company page marks every watched share class of its company seen", () => {
  // The page reads LEN; the watchlist has LEN-B (its trades count for every class).
  assert.deepEqual(watchlist.watchedCodes(["LEN", "LEN.B"], new Set(["LEN-B", "AAPL"])), ["LEN-B"]);
  assert.deepEqual(watchlist.watchedCodes(["BRK.B", "BRK-A"], new Set(["BRK-A", "BRK-B"])),
    ["BRK-B", "BRK-A"]);
  // The same code in both spellings, or no code: nothing twice, nothing empty.
  assert.deepEqual(watchlist.watchedCodes(["BRK.B", "brk-b", null], new Set(["BRK-B"])), ["BRK-B"]);
  assert.deepEqual(watchlist.watchedCodes(["MSFT"], new Set(["AAPL"])), []);
});


const translated = await load("lib/watchlist.ts", true);

test("the extended-hours line shows only with the server's price, and names a carried time", async () => {
  const { extendedLine, testI18n: i18n } = translated;
  const quote = { currency: "USD" };
  // 19:58 EDT on Friday 10/23.
  const post = { session: "post", price: "345.95", change: "0.006200", at: "2026-10-23T23:58:00Z" };
  assert.equal(extendedLine({ quote, extended: null }, "post"), null);
  assert.equal(extendedLine({ quote, extended: null }, "regular"), null);
  for (const [language, label, carried] of [["en", "Post", "Post 7:58 PM"], ["zh", "盘后", "盘后 19:58"]]) {
    await i18n.changeLanguage(language);
    // In its own session: the session's name alone, the price and the change with two digits.
    const line = extendedLine({ quote, extended: post }, "post");
    assert.deepEqual([line.label, line.price, line.change, line.tone], [label, "$345.95", "+0.62%", "text-up"]);
    // After 20:00, over a weekend or a holiday: with the time it was quoted.
    assert.equal(extendedLine({ quote, extended: post }, "closed").label, carried);
    assert.match(line.title, /10\/23|Oct 23|10月23日/);
  }
  await i18n.changeLanguage("en");
  const pre = { session: "pre", price: "94.40", change: "-0.056000", at: "2026-10-27T11:55:00Z" };
  const line = extendedLine({ quote, extended: pre }, "pre");
  assert.deepEqual([line.label, line.change, line.tone], ["Pre", "−5.60%", "text-down"]);
  assert.equal(extendedLine({ quote, extended: { ...pre, change: "0.000000" } }, "pre").tone, "");
});

test("current facts keep a visible badge when a row has several changes", () => {
  const marks = ["move", "earnings", "insider", "bell", "current"].map((kind) =>
    ({ kind, at: "2026-11-13T20:00:00Z", anchor: "chart", text: kind }));
  assert.deepEqual(signals.rowMarks(marks).shown.map((mark) => mark.kind),
    ["current", "move", "earnings"]);
  assert.equal(signals.rowMarks(marks).all.length, 5);
});

test("the list of changes: news first and the latest before, then the reader's order; a present state is none", () => {
  const mark = (kind, at) => ({ kind, at, anchor: "chart", text: kind });
  const rows = [
    { ticker: "MOVE", marks: [mark("move", "2026-12-22T20:00:00Z")] },
    { ticker: "OLD", marks: [mark("insider", "2026-12-20T20:00:00Z")] },
    { ticker: "NONE", marks: signals.changesOf([mark("current", "")]) },
    // An earnings date lies ahead of everything and is still no news.
    { ticker: "SOON", marks: [mark("earnings", "2026-12-29T21:00:00Z")] },
    { ticker: "FRESH", marks: [mark("move", "2026-12-22T20:00:00Z"), mark("bell", "2026-12-22T11:00:00Z")] },
  ];
  assert.deepEqual(signals.changedFirst(rows).map((row) => row.ticker), ["FRESH", "OLD", "MOVE", "SOON"]);
  // A finger's tap on the row goes to the news, else to the first reason.
  assert.equal(signals.leadingMark(rows[4].marks).kind, "bell");
  assert.equal(signals.leadingMark(rows[0].marks).kind, "move");
});
