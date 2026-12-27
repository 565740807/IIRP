import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const { currentTab, inTopBar, openSections, sectionsOf, tabHref } = await load("lib/sections.ts");
const { CORE_SECTIONS, CORE_TABS } = await load("lib/coreSections.ts");

const built = sectionsOf(CORE_SECTIONS, CORE_TABS);
const at = (address, sections = built) => {
  const url = new URL(address, "http://iirp.test");
  const found = currentTab(sections, url.pathname, url.searchParams);
  return found && `${found.section.key}/${found.tab.key}${found.head ? "" : " (no head)"}`;
};
/** What the top bar shows a reader, and each section's pages. */
const bar = (sections, reader) => openSections(sections, reader)
  .filter((section) => inTopBar(section, reader))
  .map((section) => `${section.key}: ${section.tabs.map((tab) => tab.key).join(" ")}`);

const SECTORS = "market: sectors_performance sectors_rotation sectors_calendar";
const RESEARCH = "research: monthly interval earnings events calendar";

test("without features the top bar has home, market, insiders and research", () => {
  assert.deepEqual(bar(built, "owner"), ["home: home", SECTORS, "insiders: insiders_latest insiders", RESEARCH]);
  assert.deepEqual(bar(built, "sandbox"), bar(built, "owner"));
});

test("a guest without an identity has no research entry; a linked analysis still shows its tabs", () => {
  assert.deepEqual(bar(built, "guest"), ["home: home", SECTORS, "insiders: insiders_latest insiders"]);
  assert.equal(at("/analysis/monthly?id=1", openSections(built, "guest")), "research/monthly");
});

const club = { key: "club", label: "ui.nav.club", order: 20 };
const page = (key, order, more = {}) => ({ section: "club", key, label: key, order, path: `/${key}`, ...more });

test("a feature's section shows only with a page the reader may open", () => {
  const sections = sectionsOf([...CORE_SECTIONS, club], [...CORE_TABS,
    page("open", 10, { guest: "read" }), page("own", 20, { guest: "sandbox" }), page("owner", 30)]);
  assert.equal(bar(sections, "owner")[1], "club: open own owner");
  assert.equal(bar(sections, "sandbox")[1], "club: open own");
  assert.equal(bar(sections, "guest")[1], "club: open");
  const closed = sectionsOf([...CORE_SECTIONS, club], [...CORE_TABS, page("owner", 30, { guest: "hidden" })]);
  assert.deepEqual(bar(closed, "guest"), bar(built, "guest"));
  assert.deepEqual(bar(sectionsOf([...CORE_SECTIONS, club], CORE_TABS), "owner"), bar(built, "owner"));
});

test("features sharing a section must agree on it; places and addresses are taken once", () => {
  const twice = sectionsOf([club, { ...club }], [page("b", 20), page("a", 10)]);
  assert.deepEqual(twice.map((section) => section.tabs.map((tab) => tab.key)), [["a", "b"]]);
  assert.throws(() => sectionsOf([club, { ...club, order: 21 }], []), /registration_conflict:section:club/);
  assert.throws(() => sectionsOf([club, { ...club, label: "other" }], []), /registration_conflict:section:club/);
  assert.throws(() => sectionsOf([club, { ...club, key: "team" }], []), /registration_conflict:sectionOrder:20/);
  assert.throws(() => sectionsOf([club], [page("a", 10), page("a", 20, { path: "/b" })]), /registration_conflict:tab:a/);
  assert.throws(() => sectionsOf([club], [page("a", 10), page("b", 10)]), /registration_conflict:tabOrder:club:10/);
  assert.throws(() => sectionsOf([club], [page("a", 10), page("b", 20, { path: "/A/" })]), /registration_conflict:tabPath/);
  assert.throws(() => sectionsOf([], [page("a", 10)]), /section_unknown:club:a/);
});

test("an address belongs to the page with the longest path and the most parameters met", () => {
  assert.equal(at("/"), "home/home");
  assert.equal(at("/sectors"), "market/sectors_performance");
  assert.equal(at("/sectors?level=group&sector=energy"), "market/sectors_performance");
  assert.equal(at("/sectors?month=3&tab=rotation"), "market/sectors_rotation");
  assert.equal(at("/sectors?tab=nonsense"), "market/sectors_performance");
  assert.equal(at("/insiders/"), "insiders/insiders");
  assert.equal(at("/insiders/latest"), "insiders/insiders_latest");
  assert.equal(at("/analysis/earnings?a=1"), "research/earnings");
  for (const other of ["/companies/0000000123", "/people/1", "/transactions/1", "/market/QQQ", "/data", "/sectorsX"]) {
    assert.equal(at(other), null, other);
  }
});

test("a detail page keeps its section highlighted; only the pages named keep the head", () => {
  const sections = sectionsOf([club], [page("list", 10, { also: ["/list/by/:code"] }), page("list_past", 20, { path: "/list/past" })]);
  assert.equal(at("/list", sections), "club/list");
  assert.equal(at("/list/by/A", sections), "club/list");
  assert.equal(at("/list/by/A/more", sections), "club/list (no head)");
  assert.equal(at("/list/42", sections), "club/list (no head)");
  assert.equal(at("/list/past", sections), "club/list_past");
});

test("the sectors' views keep the level, sector and years between them, and start afresh from elsewhere", () => {
  const rotation = CORE_TABS.find((tab) => tab.key === "sectors_rotation");
  const performance = CORE_TABS.find((tab) => tab.key === "sectors_performance");
  const kept = new URLSearchParams("level=group&years=10");
  assert.equal(tabHref(rotation, "/sectors", kept), "/sectors?level=group&years=10&tab=rotation");
  assert.equal(tabHref(performance, "/sectors", new URLSearchParams("years=10&tab=rotation")), "/sectors?years=10");
  assert.equal(tabHref(rotation, "/analysis/monthly", kept), "/sectors?tab=rotation");
  assert.equal(tabHref(performance), "/sectors");
  assert.equal(tabHref(page("b", 20, { query: { tab: "board" } })), "/b?tab=board");
});
