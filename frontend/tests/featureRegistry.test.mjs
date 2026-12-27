import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const { registerFeatures } = await load("lib/featureRegistry.ts");
const entry = name => `./features/${name}/index.tsx`;
const feature = (key) => ({ key, path: `/${key}`, routes: [{ path: `/${key}` }] });

test("empty registrations preserve empty contributions", () => {
  assert.deepEqual(registerFeatures({}, ["translation"]), { features: [], sections: [], watchlistSignals: [], resultExtensions: [], calendarExtensions: [], entityExtensions: [], searchExtensions: [], shellExtensions: [], settingsExtensions: [], dataExtensions: [], personActions: [], sectorViews: [], secContactNotes: [], marketNotes: [] });
});

test("navigation and contribution-only modules share one deterministic registry", () => {
  const first = () => null, second = () => null;
  const alpha = feature("alpha"), beta = feature("beta");
  const result = registerFeatures({
    [entry("gamma")]: { resultExtension: second },
    [entry("beta")]: { feature: beta },
    [entry("alpha")]: { feature: alpha, resultExtension: first },
  }, ["translation"]);
  assert.deepEqual(result.features, [alpha, beta]);
  assert.deepEqual(result.resultExtensions, [first, second]);
});

test("a calendar event view registers once and may be opened to guests", () => {
  const view = () => null;
  const result = registerFeatures({ [entry("alpha")]: { calendarExtension: view, guest: ["calendarExtension"] } },
    ["translation"]);
  assert.deepEqual(result.calendarExtensions, [view]);
  assert.throws(() => registerFeatures({ [entry("alpha")]: { guest: ["calendarExtension"] } }, ["translation"]),
    /extensions.guest_invalid:alpha:calendarExtension/);
});

test("side-panel marks come from features and from modules without a page", () => {
  const people = () => undefined, filings = () => undefined;
  const result = registerFeatures({
    [entry("beta")]: { watchlistSignals: filings },
    [entry("alpha")]: { feature: { ...feature("alpha"), watchlistSignals: people } },
  }, ["translation"]);
  assert.deepEqual(result.watchlistSignals, [people, filings]);
  assert.deepEqual(result.features.map(item => item.key), ["alpha"]);
});

test("duplicate feature keys, sidebar paths and route matchers fail", () => {
  for (const [kind, modify] of [
    ["key", beta => { beta.key = "alpha"; }],
    ["path", beta => { beta.path = "/ALPHA/"; }],
    ["route", beta => { beta.routes = [{ path: "/ALPHA/:name/" }]; }],
  ]) {
    const alpha = feature("alpha"), beta = feature("beta");
    alpha.routes = [{ path: "/alpha/:id" }];
    modify(beta);
    assert.throws(() => registerFeatures({
      [entry("alpha")]: { feature: alpha }, [entry("beta")]: { feature: beta },
    }, []), new RegExp(`registration_conflict:${kind}:`));
  }
});

test("routes within one module cannot duplicate parameterized matchers", () => {
  const alpha = feature("alpha");
  alpha.routes = [{ path: "/alpha/:id" }, { path: "/alpha/:name" }];
  assert.throws(() => registerFeatures({ [entry("alpha")]: { feature: alpha } }, []), /registration_conflict:route:/);
});

test("a feature's pages take their places in the sections, open to whom their routes are", () => {
  const club = { key: "club", label: "ui.nav.club", order: 20 };
  const tab = (key, order, more) => ({ section: "club", key, label: key, order, path: `/${key}`, ...more });
  const alpha = { ...feature("alpha"), sections: [club], tabs: [tab("alpha", 20)],
    routes: [{ path: "/alpha", guest: "read" }] };
  const beta = { ...feature("beta"), sections: [club],
    tabs: [tab("beta", 10), tab("board", 30, { path: "/beta", query: { tab: "board" }, guest: "hidden" })],
    routes: [{ path: "/beta", guest: "sandbox" }] };
  const { sections } = registerFeatures({ [entry("alpha")]: { feature: alpha }, [entry("beta")]: { feature: beta } }, []);
  assert.deepEqual(sections.map(({ key, tabs }) => [key, tabs.map((item) => [item.key, item.guest])]),
    [["club", [["beta", "sandbox"], ["alpha", "read"], ["board", "hidden"]]]]);
  assert.throws(() => registerFeatures({ [entry("alpha")]: { feature: { ...alpha, sections: [] } } }, []),
    /extensions.section_unknown:club:alpha/);
});

test("static routes and parameterized siblings remain valid", () => {
  const alpha = feature("alpha");
  alpha.routes = [{ path: "/alpha" }, { path: "/alpha/fixed" }, { path: "/alpha/:id" }];
  assert.deepEqual(registerFeatures({ [entry("alpha")]: { feature: alpha } }, []).features, [alpha]);
});

test("module namespaces cannot override core locales or disagree with navigation", () => {
  assert.throws(() => registerFeatures({ [entry("analysis")]: {} }, ["analysis"]), /registration_conflict:namespace:/);
  assert.throws(() => registerFeatures({ [entry("alpha")]: { feature: feature("beta") } }, []), /namespace_invalid:/);
  assert.throws(() => registerFeatures({ "./other/index.tsx": {} }, []), /namespace_invalid:/);
});

test("duplicate namespaces and result providers fail even without navigation", () => {
  assert.throws(() => registerFeatures({ [entry("alpha")]: {}, "/src/features/alpha/index.tsx": {} }, []), /registration_conflict:namespace:/);
  const source = () => null;
  assert.throws(() => registerFeatures({
    [entry("alpha")]: { resultExtension: source }, [entry("beta")]: { resultExtension: source },
  }, []), /registration_conflict:resultExtension:/);
});

test("each page contribution uses deterministic discovery and rejects duplicates", () => {
  for (const name of ["entity", "search", "shell", "settings", "data"]) {
    const first = () => null, second = () => null;
    const result = registerFeatures({ [entry("beta")]: { [`${name}Extension`]: second }, [entry("alpha")]: { [`${name}Extension`]: first } }, []);
    assert.deepEqual(result[`${name}Extensions`], [first, second]);
    assert.throws(() => registerFeatures({ [entry("beta")]: { [`${name}Extension`]: first }, [entry("alpha")]: { [`${name}Extension`]: first } }, []), /registration_conflict/);
  }
});

test("market lines keep their order and a line id taken twice fails", () => {
  const note = (id, order) => ({ id, order, Note: () => null });
  const late = note("late", 20), early = note("early", 10);
  const result = registerFeatures({ [entry("alpha")]: { marketNote: late }, [entry("beta")]: { marketNote: early } }, []);
  assert.deepEqual(result.marketNotes, [early, late]);
  assert.throws(() => registerFeatures({
    [entry("alpha")]: { marketNote: note("same", 10) }, [entry("beta")]: { marketNote: note("same", 20) },
  }, []), /registration_conflict:marketNote:same/);
});

test("a view of the sectors page has its tab at its place, open to guests when the module says so", () => {
  const view = (id, order) => ({ id, order, namespace: "alpha", View: () => null });
  const market = { sections: [{ key: "market", label: "ui.nav.market", order: 30 }], tabs: [
    { section: "market", key: "sectors_first", label: "first", order: 10, path: "/sectors" },
    { section: "market", key: "sectors_last", label: "last", order: 80, path: "/sectors", query: { tab: "last" } }] };
  const own = view("sizes", 70), open = view("other", 20);
  const { sections: [{ tabs }], sectorViews } = registerFeatures({ [entry("alpha")]: { sectorView: own },
    [entry("beta")]: { sectorView: open, guest: ["sectorView"] } }, [], market);
  assert.deepEqual(sectorViews, [own, open]);
  assert.deepEqual(tabs.map(({ key, guest }) => [key, guest]), [["sectors_first", undefined], ["sectors_other", "read"],
    ["sectors_sizes", undefined], ["sectors_last", undefined]]);
  assert.deepEqual([tabs[2].label, tabs[2].query, tabs[2].head], ["ui.nav.tab.sectors_sizes", { tab: ["sizes"] }, "own"]);
  assert.equal(tabs[2].to("/sectors", new URLSearchParams("tab=rotation&years=5")), "/sectors?tab=sizes&years=5");
  assert.throws(() => registerFeatures({ [entry("alpha")]: { sectorView: view("last", 90) } }, [], market),
    /registration_conflict:tab:sectors_last/);
});
