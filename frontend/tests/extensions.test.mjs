import assert from "node:assert/strict";
import { test } from "node:test";
import { buildSync } from "esbuild";
import { fileURLToPath } from "node:url";

const { outputFiles } = buildSync({
  stdin: { resolveDir: fileURLToPath(new URL("../src", import.meta.url)), loader: "tsx", contents: `
    import React from "react";
    import { renderToStaticMarkup } from "react-dom/server";
    import { PageContribution, PageExtensions, PageSlot, HomeSections, orderedSections, useDigestSections, usePagePanels } from "./lib/pageExtensions";
    import { EntityExtensions, EntitySlot } from "./lib/entityExtensions";
    import { SearchExtensions, SearchAction } from "./lib/searchExtensions";
    import { MarketNotes } from "./lib/marketNotes";
    export { orderedSections };
    function Digest() { return <ol>{useDigestSections().map(section => <li key={section.id}>{section.content}</li>)}</ol>; }
    const block = (id, order) => ({ children }) => <PageContribution value={{ digest: [{ id, label: id, order, content: id }] }}>{children}</PageContribution>;
    export function digest(...modules) {
      return renderToStaticMarkup(<PageExtensions sources={modules.map(([id, order]) => block(id, order))}><Digest /></PageExtensions>);
    }
    export function home(place, ...modules) {
      const sources = modules.map(sections => ({ children }) => <PageContribution value={{
        home: sections.map(([id, order, at]) => ({ id, order, place: at, content: <p data-row={id} /> })) }}>{children}</PageContribution>);
      return renderToStaticMarkup(<PageExtensions sources={sources}><main><HomeSections place={place}/></main></PageExtensions>);
    }
    function Panels({ page }) { return <ul>{usePagePanels(page).map(panel => <li key={panel.id}>{panel.content}</li>)}</ul>; }
    export function panels(page, ...modules) {
      const sources = modules.map(own => ({ children }) => <PageContribution value={{
        panels: own.map(([at, id, order]) => ({ page: at, id, label: id, order, content: id })) }}>{children}</PageContribution>);
      return renderToStaticMarkup(<PageExtensions sources={sources}><Panels page={page}/></PageExtensions>);
    }
    export function notes(compact, ...ids) {
      const sources = ids.map(([id, says]) => ({ id, order: 0, Note: ({ symbols, compact }) => says ? <p data-line={id} data-compact={String(!!compact)}>{symbols.join(",")}</p> : null }));
      return renderToStaticMarkup(<main><MarketNotes sources={sources} symbols={["^GSPC", "^NDX"]} compact={compact}/></main>);
    }
    export function absentMarket() {
      return renderToStaticMarkup(<EntityExtensions sources={[]} entity={{kind:"market",id:"^GSPC",name:"saved",ticker:null,ready:true}}><section data-core="yes">saved<EntitySlot name="sections"/><MarketNotes sources={[]} symbols={["^GSPC"]}/></section></EntityExtensions>);
    }
    export function absent() {
      return renderToStaticMarkup(<PageExtensions sources={[]}><EntityExtensions sources={[]} entity={{kind:"person",id:"42",name:"saved",ready:true}}><SearchExtensions sources={[]} term="saved"><section data-core="yes">saved<EntitySlot name="actions"/><EntitySlot name="sections"/><PageSlot name="header"/><HomeSections place="lead"/><HomeSections place="side"/><SearchAction item={{id:"42",kind:"person",name:"saved",href:"/people/42"}}/></section></SearchExtensions></EntityExtensions></PageExtensions>);
    }
  ` },
  bundle: true, write: false, platform: "node", format: "esm",
  tsconfig: fileURLToPath(new URL("../tsconfig.json", import.meta.url)),
  banner: { js: `import { createRequire } from "node:module"; const require = createRequire(${JSON.stringify(fileURLToPath(new URL("../package.json", import.meta.url)))});` },
});
const extension = await import(`data:text/javascript;base64,${Buffer.from(outputFiles[0].text).toString("base64")}`);

test("absent page, entity and search providers preserve the complete core markup", () => {
  assert.equal(extension.absent(), '<section data-core="yes">saved</section>');
});

test("the home page's places list the installed modules' blocks by order and nothing for absent ones", () => {
  assert.equal(extension.home("side"), "<main></main>");
  const state = [["state", 20, "side"]], dates = [["dates", 10, "side"], ["news", 5, "lead"]];
  assert.equal(extension.home("side", state, dates), '<main><p data-row="dates"></p><p data-row="state"></p></main>');
  assert.equal(extension.home("lead", state, dates), '<main><p data-row="news"></p></main>');
  assert.equal(extension.home("lead", state), "<main></main>");
  assert.throws(() => extension.home("side", state, [["state", 30, "side"]]), /registration_conflict:section:state/);
});

test("the digest lists the installed modules' blocks by order and nothing for absent ones", () => {
  assert.equal(extension.digest(), "<ol></ol>");
  assert.equal(extension.digest(["later", 20], ["first", 10]), "<ol><li>first</li><li>later</li></ol>");
  assert.throws(() => extension.digest(["same", 10], ["same", 20]), /registration_conflict:section:same/);
});

test("a page gets the panels made for it by order, and none of another page's", () => {
  assert.equal(extension.panels("/a"), "<ul></ul>");
  const one = [["/a", "later", 20], ["/b", "other", 1]], two = [["/a", "first", 10]];
  assert.equal(extension.panels("/a", one, two), "<ul><li>first</li><li>later</li></ul>");
  assert.equal(extension.panels("/b", one, two), "<ul><li>other</li></ul>");
  assert.throws(() => extension.panels("/a", two, two), /registration_conflict:section:first/);
});

test("section order is stable and conflicting identifiers fail visibly", () => {
  const first = { id: "a", order: 20 }, second = { id: "b", order: 10 }, third = { id: "c", order: 20 };
  assert.deepEqual(extension.orderedSections([first, second, third]), [second, first, third]);
  assert.throws(() => extension.orderedSections([first, { id: "a", order: 30 }]), /registration_conflict:section:a/);
});

test("an index page without modules keeps its own markup, and market lines render in order", () => {
  assert.equal(extension.absentMarket(), '<section data-core="yes">saved</section>');
  assert.equal(extension.notes(false), "<main></main>");
  assert.equal(extension.notes(false, ["quiet", false]), "<main></main>");
  assert.equal(extension.notes(true, ["a", true], ["b", true]),
    '<main><p data-line="a" data-compact="true">^GSPC,^NDX</p><p data-line="b" data-compact="true">^GSPC,^NDX</p></main>');
});
