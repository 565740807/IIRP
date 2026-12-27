import assert from "node:assert/strict";
import { after, test } from "node:test";
import { load } from "./load.mjs";

// The client asks for same-origin paths; the test's fetch answers them.
const NativeRequest = globalThis.Request;
globalThis.Request = class extends NativeRequest {
  constructor(input, init) {
    super(typeof input === "string" && input.startsWith("/") ? `http://iirp.test${input}` : input,
      init);
  }
};
class Failure {
  constructor(status, body) { this.status = status; this.body = body; }
}
const requests = [];
let answer = () => undefined;
globalThis.fetch = async (input) => {
  const url = new URL(input.url ?? input);
  requests.push(`${input.method ?? "GET"} ${url.pathname}`);
  const reply = answer(url) ?? defaultAnswer(url);
  const failed = reply instanceof Failure;
  return new Response(JSON.stringify(failed ? reply.body : reply), {
    status: failed ? reply.status : 200, headers: { "content-type": "application/json" } });
};

const ID = "0000000123";
let asOf = "2026-10-09T15:00:00+00:00";
function defaultAnswer(url) {
  const path = url.pathname;
  if (path === `/api/v1/companies/${ID}`) {
    return { data: { id: ID, kind: "company", status: "CURRENT", as_of: asOf, next_cursor: null,
      entity: { ticker: "DEMO", name: "DEMO CORP", other_classes: [] },
      items: [{ ticker: "DEMO", transaction_date: "2026-09-01", issuer_id: ID }] } };
  }
  if (path.endsWith("/insider-summary")) return { trades: 0, filings: [] };
  if (path === "/api/v1/insider/settings") return { window_sessions: { default: 7 } };
  if (path === "/api/v1/insider/windows") {
    return { n: 7, items: [], tickers: { DEMO: { status: "ready", fetched_at: "v1" } } };
  }
  if (path === "/api/v1/insider/bars") return { bars: [] };
  if (path.endsWith("/seasonality")) return { status: "available", months: [], years: [] };
  return new Failure(404, { detail: "missing" });
}

const { QueryClient, QueryObserver } = await import("@tanstack/react-query");
const reads = await load("lib/companyReads.ts");
const { historyKey } = await load("lib/entityHistory.ts");
const { DEFAULT_RANGE, monthsBefore, todayEt } = await load("lib/insiderPrefs.ts");
const { windowsQuery } = await load("lib/windows.ts");
const { BOARD_KEY, seenTime } = await load("lib/watchlist.ts");
const { prefetchInTurn } = await load("lib/watchPrefetch.ts");
const { knownEntity, sameCik } = await load("lib/entityHints.ts");

const clients = [];
// Kept reads hold a timer each (thirty minutes); clearing ends them.
after(() => clients.forEach((client) => client.clear()));
const fresh = () => {
  requests.length = 0;
  answer = () => undefined;
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  clients.push(client);
  return client;
};
const keys = (client) => client.getQueryCache().getAll()
  .map((query) => JSON.stringify(query.queryKey));

test("a prefetch fills the very keys the company page reads, and marks nothing seen", async () => {
  const client = fresh();
  await reads.prefetchOverview(client, ID, false);
  const page = [
    historyKey("company", ID, DEFAULT_RANGE),
    reads.summaryQuery(ID).queryKey,
    windowsQuery(7, `DEMO|2026-09-01|${ID}`, true).queryKey,
    reads.barsQuery("DEMO", monthsBefore(todayEt(), reads.CHART_MONTHS), "v1").queryKey,
    reads.seasonalityQuery(client, "DEMO", true).queryKey,
  ].map((key) => JSON.stringify(key));
  // The overview's six months are the page header's read too.
  assert.deepEqual(reads.overviewHistoryQuery(ID).queryKey,
    historyKey("company", ID, DEFAULT_RANGE));
  for (const key of page) assert.ok(keys(client).includes(key), key);
  for (const key of page) {
    assert.ok(client.getQueryData(JSON.parse(key)) !== undefined, `filled ${key}`);
  }
  assert.ok(requests.every((request) => request.startsWith("GET ")), requests.join());
  assert.ok(!requests.some((request) => request.includes("/seen")));
  // One request per read, one at a time (the settings were not cached yet).
  assert.equal(requests.length, 6);
});

test("a company read lately, or being read, is not asked again", async () => {
  const client = fresh();
  await reads.prefetchOverview(client, ID);
  const first = requests.length;
  await reads.prefetchOverview(client, ID);
  assert.equal(requests.length, first);
});

test("the seen time is the shown read's own, neither earlier nor later", async () => {
  const client = fresh();
  asOf = "2026-10-09T15:00:00+00:00";
  await reads.prefetchOverview(client, ID);
  // The page opens on the prefetched read and reads it again behind it.
  asOf = "2026-10-09T15:05:00+00:00";
  const observer = new QueryObserver(client, { ...reads.overviewHistoryQuery(ID), staleTime: 0 });
  const unsubscribe = observer.subscribe(() => {});
  const seen = () => {
    const result = observer.getCurrentResult();
    return seenTime({ data: result.data, error: result.error,
      placeholder: result.isPlaceholderData });
  };
  assert.equal(observer.getCurrentResult().isFetching, true);
  assert.equal(seen(), "2026-10-09T15:00:00+00:00");
  while (client.isFetching()) await new Promise((resolve) => setTimeout(resolve, 2));
  assert.equal(seen(), "2026-10-09T15:05:00+00:00");
  unsubscribe();
  // A placeholder, a failure or a company never fetched marks nothing.
  const data = { as_of: asOf, status: "CURRENT" };
  assert.equal(seenTime({ data, placeholder: true }), null);
  assert.equal(seenTime({ data, error: new Error("busy") }), null);
  assert.equal(seenTime({ data: { ...data, status: "NOT_FETCHED" } }), null);
});

test("idle reads go one company at a time and stop at a busy database", async () => {
  let open = 0;
  let most = 0;
  const done = [];
  const read = (failing) => async (id) => {
    open += 1;
    most = Math.max(most, open);
    await new Promise((resolve) => setTimeout(resolve, 5));
    open -= 1;
    if (failing[id]) throw failing[id];
    done.push(id);
  };
  const idle = () => Promise.resolve();
  assert.equal(await prefetchInTurn(["A", "B", "C"], read({}), idle, () => false), "done");
  assert.deepEqual(done, ["A", "B", "C"]);
  assert.equal(most, 1);
  done.length = 0;
  const busy = { status: 503 };
  assert.equal(await prefetchInTurn(["A", "B", "C"], read({ B: busy }), idle, () => false), "busy");
  assert.deepEqual(done, ["A"]);
  // Another failure skips that company only.
  done.length = 0;
  assert.equal(await prefetchInTurn(["A", "B", "C"], read({ B: { status: 404 } }), idle,
    () => false), "done");
  assert.deepEqual(done, ["A", "C"]);
  // Hidden or left: no further company is read.
  done.length = 0;
  let stopped = false;
  const stopping = async () => { stopped = done.length > 0; };
  assert.equal(await prefetchInTurn(["A", "B", "C"], read({}), stopping, () => stopped),
    "stopped");
  assert.deepEqual(done, ["A"]);
});

test("a name known elsewhere is the same CIK's", () => {
  const client = fresh();
  assert.equal(sameCik("0000000123", "123"), true);
  assert.equal(sameCik("0000000123", "0000001234"), false);
  client.setQueryData(["search", "demo"], { items: [
    { kind: "company", id: "124", name: "OTHER CO", href: "/companies/0000000124", ticker: "OTH" },
    { kind: "security", id: "s1", name: "DEMO CORP", href: `/companies/${ID}`, ticker: "DEMO" },
  ] });
  assert.deepEqual(knownEntity(client, "company", ID), { name: "DEMO CORP", ticker: "DEMO" });
  assert.equal(knownEntity(client, "company", "0000000999"), null);
  assert.equal(knownEntity(client, "person", ID), null);
  // The watchlist panel's row comes first; a row of another company is not taken.
  client.setQueryData(BOARD_KEY, { items: [
    { ticker: "OTH", name: "OTHER CO", issuer_id: "0000000124" },
    { ticker: "DEMOB", name: "Demo Corp", issuer_id: "123" },
  ] });
  assert.deepEqual(knownEntity(client, "company", ID), { name: "Demo Corp", ticker: "DEMOB" });
});
