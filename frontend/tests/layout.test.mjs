import assert from "node:assert/strict";
import fs from "node:fs";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { buildSync } from "esbuild";

// The page skeletons drawn to HTML: what is there without a browser's measuring.
const { outputFiles } = buildSync({
  stdin: {
    contents: `
      import { renderToStaticMarkup } from "react-dom/server.edge";
      import { MemoryRouter } from "react-router-dom";
      import { EntityLayout } from "@/components/layout/entity-layout";
      import { ListLayout } from "@/components/layout/list-layout";
      import { OverviewLayout } from "@/components/layout/overview-layout";
      import { SettingsLayout } from "@/components/layout/settings-layout";
      import { StudyLayout } from "@/components/layout/study-layout";
      import { Cell } from "@/components/layout/cells";
      import { PageHead } from "@/components/layout/page-head";
      const html = (node) => renderToStaticMarkup(<MemoryRouter>{node}</MemoryRouter>);
      const Nothing = () => null;
      const tabs = [{ key: "a", label: "Alpha", to: "/a" }, { key: "b", label: "Beta", to: "/b", state: 1 }];
      export const head = html(<PageHead title="Name" tabs={tabs} current="b" tabsLabel="Pages"
        back={{ to: "/", label: "Home" }} time={{ full: "Until 6:42 PM", short: "6:42 PM" }} note="A note"
        actions={<i>do</i>} />);
      export const oneTab = html(<PageHead title="Name" tabs={tabs.slice(0, 1)} current="a" time="6:42 PM" />);
      export const list = html(<ListLayout head="head" notice={<Nothing />} summary={false}>rows</ListLayout>);
      export const stock = html(<EntityLayout head="head" chart="chart" topics="topics" topic="topic"
        second="second" below={<Nothing />} />);
      export const overview = html(<OverviewLayout head="head" strip={false} main="main" side={<Nothing />} />);
      export const cells = html(<OverviewLayout><p>any blocks</p></OverviewLayout>);
      export const study = html(<StudyLayout head="head" answer="answer">
        <Cell span={7} huge={4} chart>a</Cell><Cell span={4}>b</Cell><Cell span={5} from={1600}>c</Cell>
        <Cell span={12}><Nothing /></Cell></StudyLayout>);
      export const start = html(<StudyLayout head="head" start="form" startAside={<Nothing />} />);
      export const settings = html(<SettingsLayout label="Settings" current="b" groups={[
        { label: "Mine", items: [{ key: "a", label: "Alpha", to: "/a" }, { key: "b", label: "Beta", to: "/b", mark: 2 }] },
        ]}>content</SettingsLayout>);
    `,
    resolveDir: fileURLToPath(new URL("../src", import.meta.url)), loader: "tsx",
  },
  bundle: true, write: false, platform: "browser", format: "esm", jsx: "automatic",
  define: { "process.env.NODE_ENV": '"production"' }, logLevel: "error",
  tsconfig: fileURLToPath(new URL("../tsconfig.json", import.meta.url)),
});
const { head, oneTab, list, stock, overview, cells, study, start, settings } = await import(
  `data:text/javascript;base64,${Buffer.from(outputFiles[0].text).toString("base64")}`);
const css = fs.readFileSync(new URL("../src/index.css", import.meta.url), "utf8");
const source = (name) => fs.readFileSync(new URL(`../src/${name}`, import.meta.url), "utf8");

test("a page's head: one h1, links for its tabs with the current one marked, both times", () => {
  assert.equal(head.match(/<h1/g).length, 1);
  // "header" is the application's top bar alone, for the styles and tests that look for it.
  assert.doesNotMatch(head, /<header/);
  assert.match(head, /<nav aria-label="Pages"[^>]*data-section-tabs/);
  assert.match(head, /<a [^>]*aria-current="page"[^>]*href="\/b"/);
  assert.equal(head.match(/aria-current/g).length, 1);
  // The shorter time is for the eye: a screen reader hears the full one, a tap shows it.
  assert.match(head, /<span aria-hidden="true" title="Until 6:42 PM"[^>]*>6:42 PM<\/span>/);
  assert.match(head, /data-page-back[^>]*href="\/"|href="\/"[^>]*data-page-back/);
  assert.match(head, /data-page-note[^>]*>A note</);
});

test("a single tab is not drawn", () => {
  assert.doesNotMatch(oneTab, /data-section-tabs|<nav/);
  assert.match(oneTab, /data-page-time[^>]*>6:42 PM</);
});

test("a part with nothing in it, or that draws nothing, is an empty element that takes no room", () => {
  for (const name of ["notice", "filters", "summary", "preview"])
    assert.match(list, new RegExp(`data-slot="${name}" class="[^"]*empty:hidden[^"]*"></div>`), name);
  assert.match(stock, /data-slot="below" class="[^"]*empty:hidden[^"]*"><\/div>/);
});

test("the chart comes before its topics, and the second topic only where there is room", () => {
  assert.ok(stock.indexOf('data-slot="chart"') < stock.indexOf('data-slot="topics"'));
  assert.ok(stock.indexOf('data-slot="topics"') < stock.indexOf('data-slot="below"'));
  assert.doesNotMatch(stock, />second</);
});

test("an overview has its columns, or any blocks in their place", () => {
  assert.match(overview, /data-slot="main"[^>]*>main</);
  for (const name of ["strip", "side"])
    assert.match(overview, new RegExp(`data-slot="${name}" class="[^"]*empty:hidden[^"]*"></div>`), name);
  assert.doesNotMatch(cells, /data-slot="(main|side)"/);
});

test("a cell says how many of the twelve columns it takes at each width", () => {
  const spans = [...study.matchAll(/style="([^"]*--mid[^"]*)"/g)]
    .map(([, style]) => [...style.matchAll(/--(\w+):(\d+)/g)].map(([, name, columns]) => `${name} ${columns}`).join(", "));
  assert.deepEqual(spans, ["mid 12, wide 7, late 7, huge 4", "mid 6, wide 4, late 4, huge 4",
    "mid 12, wide 12, late 5, huge 5", "mid 12, wide 12, late 12, huge 12"]);
  assert.match(study, /data-span="12"[^>]*class="[^"]*empty:hidden[^"]*"><\/div>/);
});

test("before its answer a study shows the form alone", () => {
  assert.match(start, /data-slot="start"[^>]*>form</);
  assert.match(start, /data-slot="start-aside" class="[^"]*empty:hidden[^"]*"><\/div>/);
  assert.doesNotMatch(start, /data-slot="cells"/);
});

test("the subjects of the settings are links in a named list, with the current one marked", () => {
  assert.match(settings, /<nav aria-label="Settings"/);
  assert.equal(settings.match(/aria-current="page"/g).length, 1);
  assert.match(settings, /data-subject="b" aria-current="page"[^>]*href="\/b"/);
});

test("the arrangements the styles name are the ones a component can ask about", () => {
  const named = [...css.matchAll(/^@custom-variant page-(\w+)/gm)].map(([, name]) => name);
  assert.deepEqual(named, ["mid", "wide", "roomy", "huge"]);
  const [, sizes] = /const SIZES = \[([^\]]+)\]/.exec(source("lib/pageWidth.ts"));
  assert.deepEqual(sizes.match(/\w+/g), ["narrow", ...named]);
  for (const name of named) assert.match(source("components/layout/frame.tsx"), new RegExp(`page-${name}:\\[--page:${name}\\]`));
});
