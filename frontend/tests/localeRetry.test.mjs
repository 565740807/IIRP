import assert from "node:assert/strict";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { buildSync } from "esbuild";

const { outputFiles } = buildSync({
  stdin: { contents: 'export { initialize, default as i18n } from "./i18n";', loader: "ts",
    resolveDir: fileURLToPath(new URL("../src", import.meta.url)) },
  bundle: true, write: false, platform: "node", format: "esm",
});
const { initialize, i18n } = await import(
  `data:text/javascript;base64,${Buffer.from(outputFiles[0].text).toString("base64")}`);

test("a dictionary whose download is dropped as the page opens is asked for again", async () => {
  let asked = 0;
  await initialize({ "./features/sample/generated/entry-en.json": async () => {
    asked += 1;
    if (asked < 3) throw new TypeError("Failed to fetch dynamically imported module");
    return { default: { "sample.ui.name": "Sample name" } };
  } });
  assert.equal(asked, 3);
  assert.equal(i18n.t("sample.ui.name"), "Sample name");
});
