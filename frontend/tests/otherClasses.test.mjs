import assert from "node:assert/strict";
import { test } from "node:test";
import { buildSync } from "esbuild";
import { fileURLToPath } from "node:url";

const { outputFiles } = buildSync({
  stdin: {
    contents: 'export { OtherClasses } from "@/components/insider/OtherClasses"; export { initialize, default as i18n } from "@/i18n"; export { createElement } from "react"; export { renderToStaticMarkup } from "react-dom/server";',
    resolveDir: fileURLToPath(new URL("../src", import.meta.url)), loader: "ts",
  },
  bundle: true, write: false, platform: "node", format: "esm",
  tsconfig: fileURLToPath(new URL("../tsconfig.json", import.meta.url)),
  banner: { js: `import { createRequire } from "node:module"; const require = createRequire(${JSON.stringify(fileURLToPath(import.meta.url))});` },
});
const { createElement: h, renderToStaticMarkup: render, OtherClasses, initialize, i18n } =
  await import(`data:text/javascript;base64,${Buffer.from(outputFiles[0].text).toString("base64")}`);
await initialize();
await i18n.loadNamespaces(["insider"]);

for (const [language, also, reads] of [["en", /Also LEN-B, LEN-C/, /read LEN/], ["zh", /另有 LEN-B, LEN-C/, /按 LEN 读取/]]) {
  test(`a company's other share classes are named beside its code in ${language}`, async () => {
    await i18n.changeLanguage(language);
    const html = render(h(OtherClasses, { ticker: "LEN", others: ["LEN-B", "LEN-C"] }));
    assert.match(html, /data-other-classes/);
    assert.match(html, also);
    assert.match(html, reads);
  });
}

test("a company with one class names no other", () => {
  assert.equal(render(h(OtherClasses, { ticker: "DEMO", others: [] })), "");
  assert.equal(render(h(OtherClasses, { ticker: "DEMO", others: undefined })), "");
});
