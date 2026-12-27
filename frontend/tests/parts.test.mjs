import assert from "node:assert/strict";
import fs from "node:fs";
import { test } from "node:test";
import { load } from "./load.mjs";

const { leadsTo, pageNamespaces, part, placed, preloadPage } = await load("lib/parts.tsx");
const at = (href) => {
  const { pathname, search } = new URL(href, "http://127.0.0.1");
  return { pathname, search };
};

test("a part's place names a page, a tab of it, or the page without a tab", () => {
  assert.equal(placed(["/data"], at("/data")), true);
  assert.equal(placed(["/data"], at("/data/supplement")), false);
  assert.equal(placed(["/companies/:id"], at("/companies/0000000123?tab=news")), true);
  assert.equal(placed(["/companies/:id?tab=news"], at("/companies/0000000123?tab=news&n=5")), true);
  assert.equal(placed(["/companies/:id?tab=news"], at("/companies/0000000123")), false);
  assert.equal(placed(["/companies/:id?tab="], at("/companies/0000000123?n=5")), true);
  assert.equal(placed(["/companies/:id?tab="], at("/companies/0000000123?tab=news")), false);
  assert.equal(placed(["/sample", "/sample/:view"], at("/sample/list")), true);
});

test("opening a page loads its own parts only, once, and a failed one again", async () => {
  const loads = [];
  let broken = true;
  const named = (name, places, namespaces) => part(async () => {
    loads.push(name);
    if (name === "broken" && broken) throw new Error("not reached");
    return () => null;
  }, { at: places, namespaces });
  named("page", ["/sample"], ["sample", "analysis"]);
  named("card", ["/sample"], ["sample"]);
  named("other", ["/elsewhere"], ["other"]);
  named("broken", ["/sample"]);
  assert.deepEqual(pageNamespaces(at("/sample")), ["sample", "analysis"]);
  await preloadPage(at("/sample"));
  assert.deepEqual(loads, ["page", "card", "broken"]);
  broken = false;
  await preloadPage(at("/sample"));
  await preloadPage(at("/sample"));
  assert.deepEqual(loads, ["page", "card", "broken", "broken"]);
});

test("a part aside is loaded with the page, which does not wait for it", async () => {
  let asked = 0;
  part(() => { asked += 1; return new Promise(() => {}); }, { at: ["/aside"], aside: true });
  await preloadPage(at("/aside"));
  assert.equal(asked, 1);
});

test("an address of its own is not also the page of a pattern that fits it", async () => {
  const loads = [];
  const named = (name, place) => part(async () => { loads.push(name); return () => null; }, { at: [place] });
  named("list", "/kinds/list");
  named("one", "/kinds/:id");
  await preloadPage(at("/kinds/list"));
  assert.deepEqual(loads, ["list"]);
  await preloadPage(at("/kinds/7"));
  assert.deepEqual(loads, ["list", "one"]);
});

test("what stands on every page is loaded with an address of its own too", async () => {
  const loads = [];
  const named = (name, place) => part(async () => { loads.push(name); return () => null; }, { at: [place], aside: true });
  named("mark", "/all/*");
  named("page", "/all/list");
  await preloadPage(at("/all/list"));
  assert.deepEqual(loads, ["mark", "page"]);
});

test("an address that leads on loads the next page's parts too, without waiting for them", async () => {
  const loads = [];
  part(async () => { loads.push("finder"); return () => null; }, { at: ["/old/:id"] });
  part(() => { loads.push("next"); return new Promise(() => {}); }, { at: ["/new/:id?tab=facts"], namespaces: ["facts"] });
  part(async () => { loads.push("other tab"); return () => null; }, { at: ["/new/:id?tab=other"] });
  leadsTo("/old/:id", { pathname: "/new/0", search: "?tab=facts" });
  await preloadPage(at("/old/7"));
  assert.deepEqual(loads, ["finder", "next"]);
  assert.deepEqual(pageNamespaces(at("/old/7")), ["facts"]);
});

test("the parts a page's own code lists are loaded with it", async () => {
  const loads = [];
  part(async () => {
    loads.push("page");
    part(async () => { loads.push("tab"); return () => null; }, { at: ["/nested"] });
    return () => null;
  }, { at: ["/nested"] });
  await preloadPage(at("/nested"));
  assert.deepEqual(loads, ["page", "tab"]);
});

test("no module's page is a lazy component: it would be loaded only once the shell is drawn", () => {
  const home = new URL("../src/features/", import.meta.url);
  const found = fs.readdirSync(home).flatMap((name) => {
    const file = new URL(`${name}/index.tsx`, home);
    if (!fs.existsSync(file)) return [];
    const text = fs.readFileSync(file, "utf8");
    return [...text.matchAll(/const (\w+) = lazy\(/g)].map(([, page]) => page)
      .filter((page) => new RegExp(`element: *<${page}\\b`).test(text)).map((page) => `${name}: ${page}`);
  });
  assert.deepEqual(found, []);
});

test("a part's code brings the parts drawn beside it; one that fails is left to its own drawing", async () => {
  const loads = [];
  const beside = part(async () => { loads.push("beside"); return () => null; }, { at: [] });
  const broken = part(async () => { loads.push("broken"); throw new Error("chunk"); }, { at: [] });
  part(async () => { loads.push("page"); return () => null; }, { at: ["/beside"], beside: () => [beside, broken] });
  await preloadPage({ pathname: "/beside", search: "" });
  assert.deepEqual(loads.sort(), ["beside", "broken", "page"]);
});
