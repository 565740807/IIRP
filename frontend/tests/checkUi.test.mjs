import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { compare, counts, explain, LOWER, placesIn, problems, readKnown, RULES, settle, writeKnown }
  from "../check-ui.mjs";

const SAMPLE = fs.readFileSync(new URL("samples/ui.tsx", import.meta.url), "utf8");
const NAME = "src/pages/Sample.tsx";

test("no page has more controls, sizes, colors, cards or breakpoints of its own than it had", (t) => {
  const found = problems();
  const { more, fewer } = compare(counts(found), readKnown().known);
  for (const { file, rule, count, before } of fewer) t.diagnostic(`${file} ${rule}: ${before} known, ${count} left`);
  if (fewer.length) t.diagnostic(`lower the known counts: ${LOWER}`);
  assert.equal(more.length, 0, `\n${explain(more, found).join("\n")}\n(which component to use: docs/UI.zh-CN.md; `
    + "code that moved here from another file: node check-ui.mjs --accept <file>)");
});

test("each rule finds what it is for and nothing beside it", () => {
  const expected = SAMPLE.split("\n").flatMap((text, index) =>
    (/expect: ([a-z ]+)/.exec(text)?.[1].trim().split(" ") ?? []).map((rule) => `${index + 1} ${rule}`));
  const found = placesIn(NAME, SAMPLE).map(({ line, rule }) => `${line} ${rule}`);
  assert.deepEqual(found.sort(), expected.sort());
  assert.deepEqual(Object.keys(RULES).filter((rule) => !expected.some((item) => item.endsWith(` ${rule}`))), []);
});

// With a rule on ``body:has(…)``, every node added anywhere has the whole page styled again.
test("no style of the page asks what is in the body", () => {
  const css = fs.readFileSync(new URL("../src/index.css", import.meta.url), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  assert.doesNotMatch(css, /\b(body|html|:root|#root):has\(/);
});

test("the colors file may hold colors and the skeletons breakpoints", () => {
  const rules = (name, text) => placesIn(name, text).map(({ rule }) => rule);
  const color = 'export const UP = "#137333";';
  assert.deepEqual(rules("src/lib/colors.ts", color), []);
  assert.deepEqual(rules("src/lib/other.ts", color), ["color"]);
  assert.deepEqual(rules("src/lib/chartTheme.ts", color), []);
  const grid = 'export const Page = () => <div className="md:grid text-[11px]" />;';
  assert.deepEqual(rules("src/components/layout/Overview.tsx", grid), ["size"]);
  assert.deepEqual(rules(NAME, grid), ["breakpoint", "size"]);
});

test("a count may fall, never grow, and a new file starts at none", () => {
  const known = { "src/a.tsx": { button: 2, size: 1 }, "src/gone.tsx": { table: 1 } };
  const now = { "src/a.tsx": { button: 1, size: 2 }, "src/new.tsx": { input: 1 } };
  const { more, fewer } = compare(now, known);
  assert.deepEqual(more.map(({ file, rule, count, before }) => [file, rule, before, count]),
    [["src/a.tsx", "size", 1, 2], ["src/new.tsx", "input", 0, 1]]);
  assert.deepEqual(fewer.map(({ file, rule }) => [file, rule]), [["src/a.tsx", "button"], ["src/gone.tsx", "table"]]);
  assert.deepEqual(settle(now, known), { "src/a.tsx": { button: 1, size: 1 } });
  assert.deepEqual(settle(now, known, ["src/new.tsx"]),
    { "src/a.tsx": { button: 1, size: 1 }, "src/new.tsx": { input: 1 } });
  assert.equal(compare({ "src/a.tsx": { reason: 1 } }, { "src/a.tsx": { reason: 1 } }).more.length, 1);
});

test("a control too many names the component to use and the place", () => {
  const found = placesIn(NAME, "export const Page = () => <button>x</button>;");
  const [said] = explain(compare(counts(found), {}).more, found);
  assert.match(said, /none known\. a bare <button>: use Button, /);
  assert.match(said, /src\/pages\/Sample\.tsx:1 /);
});

test("each module keeps its own counts, one number a line and in order", () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "check-ui-"));
  try {
    const put = (name, text) => {
      fs.mkdirSync(path.dirname(path.join(root, name)), { recursive: true });
      fs.writeFileSync(path.join(root, name), text);
    };
    put("check-ui.json", "{}\n");
    put("src/features/one/index.tsx", "export {};\n");
    put("src/components/own/check-ui.json", '{"src/components/data/Own.tsx": {"table": 1}}');
    const next = { "src/pages/B.tsx": { size: 1, button: 2 }, "src/pages/A.tsx": { table: 1 },
      "src/features/one/form/X.tsx": { input: 1 }, "src/components/own/Y.tsx": { card: 1 },
      "src/components/data/Own.tsx": { table: 1 } };
    writeKnown(next, readKnown(root), root);
    const read = (name) => fs.readFileSync(path.join(root, name), "utf8");
    assert.equal(read("check-ui.json"), `{
  "src/pages/A.tsx": {
    "table": 1
  },
  "src/pages/B.tsx": {
    "button": 2,
    "size": 1
  }
}
`);
    assert.deepEqual(Object.keys(JSON.parse(read("src/features/one/check-ui.json"))), ["src/features/one/form/X.tsx"]);
    assert.deepEqual(Object.keys(JSON.parse(read("src/components/own/check-ui.json"))),
      ["src/components/data/Own.tsx", "src/components/own/Y.tsx"]);
    assert.deepEqual(readKnown(root).known, next);
    put("src/features/one/check-ui.json", '{"src/pages/A.tsx": {"table": 1}}');
    assert.throws(() => readKnown(root), /in both/);
  } finally {
    fs.rmSync(root, { recursive: true });
  }
});
