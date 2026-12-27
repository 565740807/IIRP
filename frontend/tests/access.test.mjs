import assert from "node:assert/strict";
import { test } from "node:test";
import { buildSync } from "esbuild";
import { fileURLToPath } from "node:url";

// One bundle, so the registry, the access marks and the renderer share their state and React.
const { outputFiles } = buildSync({
  stdin: {
    contents: 'export * from "@/lib/access"; export { registerFeatures } from "@/lib/featureRegistry"; '
      + 'export { retryQuery } from "@/lib/busy"; '
      + 'export { GuestPage } from "@/components/shell/Guest"; '
      + 'export { createElement } from "react"; export { renderToStaticMarkup } from "react-dom/server"; '
      + 'export { MemoryRouter } from "react-router-dom";',
    resolveDir: fileURLToPath(new URL("../src", import.meta.url)), loader: "ts",
  },
  bundle: true, write: false, platform: "node", format: "esm",
  tsconfig: fileURLToPath(new URL("../tsconfig.json", import.meta.url)),
  loader: { ".json": "json" },
  // The server renderer requires Node built-ins at run time.
  banner: { js: `import { createRequire } from "node:module"; const require = createRequire(${JSON.stringify(fileURLToPath(import.meta.url))});` },
});
const access = await import(`data:text/javascript;base64,${Buffer.from(outputFiles[0].text).toString("base64")}`);
const {
  createElement: h, renderToStaticMarkup: render, MemoryRouter, GuestPage, OwnerOnly,
  forGuest, guestRefused, isGuest, loadAccess, registerFeatures, retryQuery, setGuest, useGuest,
} = access;

const entry = name => `./features/${name}/index.tsx`;
const inRouter = child => render(h(MemoryRouter, null, child));

test("the mode comes from the server's access read; an unanswered read is the owner's", async () => {
  setGuest(false);
  assert.equal(await loadAccess(async () => ({ data: { guest: true } })), true);
  assert.equal(isGuest(), true);
  assert.equal(await loadAccess(async () => ({ data: { guest: false } })), false);
  setGuest(true);
  assert.equal(await loadAccess(async () => { throw new TypeError("offline"); }, []), false);
  setGuest(true);
  // A refused or failed answer has no data.
  assert.equal(await loadAccess(async () => ({ error: { detail: "unavailable" } }), []), false);
  assert.equal(isGuest(), false);
});

test("a read turned away as the page opens is made again before the shell is chosen", async () => {
  setGuest(false);
  const answers = [{ error: { detail: "busy" } }, null, { data: { guest: true, identity: true } }];
  let asked = 0;
  const read = async () => { const answer = answers[asked++]; if (!answer) throw new TypeError("offline"); return answer; };
  assert.equal(await loadAccess(read, [1, 1, 1]), true);
  assert.equal(asked, 3);
  assert.equal(isGuest(), true);
  setGuest(false);
});

test("useGuest reads the mode set before the render", () => {
  const Probe = () => h("i", null, String(useGuest()));
  setGuest(false);
  assert.equal(render(h(Probe)), "<i>false</i>");
  setGuest(true);
  assert.equal(render(h(Probe)), "<i>true</i>");
  setGuest(false);
});

test("OwnerOnly shows its children to the owner and nothing to a guest", () => {
  const tree = () => h("div", null, h(OwnerOnly, null, h("button", null, "settings")), h("span", null, "shared"));
  setGuest(false);
  assert.equal(render(tree()), "<div><button>settings</button><span>shared</span></div>");
  setGuest(true);
  assert.equal(render(tree()), "<div><span>shared</span></div>");
  setGuest(false);
});

test("a guest opens only pages marked read; the others say they are unavailable", () => {
  const page = h("p", null, "page");
  setGuest(false);
  for (const guest of ["read", "hidden", undefined]) assert.equal(inRouter(h(GuestPage, { guest }, page)), "<p>page</p>");
  setGuest(true);
  assert.equal(inRouter(h(GuestPage, { guest: "read" }, page)), "<p>page</p>");
  for (const guest of ["hidden", undefined]) {
    const markup = inRouter(h(GuestPage, { guest }, page));
    assert.match(markup, /data-guest-unavailable/);
    assert.match(markup, /href="\/"/);
    assert.doesNotMatch(markup, /<p>page<\/p>/);
  }
  setGuest(false);
});

test("a guest's pages mount only the contributions a module opened to guests", () => {
  const shell = () => null, settings = () => null, entity = () => null, other = () => null, mark = () => null;
  const note = { id: "note", order: 1, Note: () => null };
  const result = registerFeatures({
    [entry("alpha")]: {
      feature: { key: "alpha", path: "/alpha", routes: [{ path: "/alpha", guest: "read" }], tickerMark: mark },
      shellExtension: shell, settingsExtension: settings, entityExtension: entity, marketNote: note,
      guest: ["shellExtension", "marketNote", "tickerMark"],
    },
    [entry("beta")]: { entityExtension: other },
  }, ["translation"]);
  assert.deepEqual(forGuest(result.shellExtensions, false), [shell]);
  assert.deepEqual(forGuest(result.shellExtensions, true), [shell]);
  assert.deepEqual(forGuest(result.settingsExtensions, true), []);
  assert.deepEqual(forGuest(result.entityExtensions, false), [entity, other]);
  assert.deepEqual(forGuest(result.entityExtensions, true), []);
  assert.deepEqual(forGuest(result.marketNotes, true), [note]);
  assert.deepEqual(forGuest([mark], true), [mark]);
});

test("a module cannot open a contribution it does not have", () => {
  for (const module of [{ guest: ["shellExtension"] }, { guest: ["tickerMark"], feature: { key: "alpha", path: "/alpha", routes: [] } }]) {
    assert.throws(() => registerFeatures({ [entry("alpha")]: module }, []), /extensions.guest_invalid:alpha:/);
  }
});

test("a guest's refusal is told apart and never retried", () => {
  const refused = { status: 403, detail: { code: "guest.read_only", params: {} } };
  const hidden = { status: 403, detail: JSON.stringify({ code: "guest.owner_only", params: {} }) };
  const other = { status: 403, detail: { code: "http.client_header_missing", params: {} } };
  assert.equal(guestRefused(refused), true);
  assert.equal(guestRefused(hidden), true);
  for (const error of [other, { status: 500, detail: refused.detail }, new Error("offline"), null]) assert.equal(guestRefused(error), false);
  assert.equal(retryQuery(0, refused), false);
  assert.equal(retryQuery(0, hidden), false);
  assert.equal(retryQuery(0, other), true);
});
