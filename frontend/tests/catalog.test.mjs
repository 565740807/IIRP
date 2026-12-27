import assert from "node:assert/strict";
import fs from "node:fs";
import { test } from "node:test";

const catalog = new URL("../src/catalog/", import.meta.url);
const names = (directory, end) => fs.readdirSync(new URL(directory, catalog))
  .filter((name) => name.endsWith(end)).map((name) => name.slice(0, -end.length));

test("every example has its words in both languages", () => {
  const words = names("locales/", ".json");
  assert.deepEqual(names("examples/", ".tsx").filter((name) => !words.includes(name)), []);
  for (const name of words) {
    const { en, zh, ...others } = JSON.parse(fs.readFileSync(new URL(`locales/${name}.json`, catalog), "utf8"));
    assert.deepEqual(Object.keys(others), [], name);
    assert.deepEqual(Object.keys(zh), Object.keys(en), name);
  }
});

test("the application starts from index.html alone and imports nothing of the catalog", () => {
  assert.doesNotMatch(fs.readFileSync(new URL("../vite.config.ts", import.meta.url), "utf8"), /catalog/);
  assert.doesNotMatch(fs.readFileSync(new URL("../index.html", import.meta.url), "utf8"), /catalog/);
  const source = new URL("../src/", import.meta.url);
  const importing = fs.readdirSync(source, { recursive: true })
    .filter((name) => /\.tsx?$/.test(name) && !name.startsWith("catalog"))
    .filter((name) => /["'/]catalog\/|["']\.\.?\/catalog["']/.test(fs.readFileSync(new URL(name, source), "utf8")));
  assert.deepEqual(importing, []);
});
