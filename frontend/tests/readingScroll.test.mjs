import assert from "node:assert/strict";
import { test } from "node:test";
import { build } from "esbuild";
import { fileURLToPath } from "node:url";

// Exercise the real hook's browser events across the gap between history changing
// and React committing the next page. Layout and data arrival are controlled here.
const { outputFiles } = await build({
  entryPoints: [fileURLToPath(new URL("../src/lib/readingScroll.ts", import.meta.url))],
  bundle: true, write: false, platform: "node", format: "esm",
  plugins: [{ name: "hook-host", setup(build) {
    build.onResolve({ filter: /^(react|react-router-dom)$/ }, args =>
      ({ path: args.path, namespace: "hook-host" }));
    build.onLoad({ filter: /.*/, namespace: "hook-host" }, () => ({ contents: `
      export const useRef = value => globalThis.reading.ref ??= { current: value };
      export const useLayoutEffect = effect => { globalThis.reading.effect = effect; };
      export const useLocation = () => globalThis.reading.location;
      export const useNavigationType = () => globalThis.reading.type;
    ` }));
  } }],
});
const { useReadingScroll } = await import(
  `data:text/javascript;base64,${Buffer.from(outputFiles[0].text).toString("base64")}`);

function browser() {
  const storage = new Map();
  const frames = new Map();
  let frame = 0;
  const root = { scrollHeight: 3600, clientHeight: 600,
    style: { overflowAnchor: "", getPropertyPriority: () => "",
      setProperty(name, value) { if (name === "overflow-anchor") this.overflowAnchor = value; } } };
  const host = Object.assign(new EventTarget(), {
    scrollY: 0, location: { pathname: "/", search: "" },
    history: { state: { key: "home" }, scrollRestoration: "auto" },
    scrollTo({ top }) { this.scrollY = Math.max(0, Math.min(top, root.scrollHeight - 600)); },
    requestAnimationFrame(fn) { frames.set(++frame, fn); return frame; },
    cancelAnimationFrame(id) { frames.delete(id); },
  });
  const observers = [];
  class Observer {
    constructor(fn) { this.fn = fn; observers.push(this); }
    observe() { this.active = true; }
    disconnect() { this.active = false; }
  }
  globalThis.window = host;
  globalThis.document = Object.assign(new EventTarget(), { documentElement: root, body: {} });
  globalThis.sessionStorage = { getItem: key => storage.get(key) ?? null,
    setItem: (key, value) => storage.set(key, value) };
  globalThis.ResizeObserver = globalThis.MutationObserver = Observer;
  globalThis.reading = { location: { pathname: "/", search: "", key: "home" }, type: "POP" };
  let cleanup;
  const commit = () => {
    cleanup?.();
    useReadingScroll();
    cleanup = globalThis.reading.effect();
  };
  const navigate = (pathname, key, type = "PUSH") => {
    Object.assign(host.location, { pathname, search: "" });
    host.history.state = { key };
    globalThis.reading.location = { pathname, search: "", key };
    globalThis.reading.type = type;
  };
  return { host, root, storage, commit, navigate,
    scroll(top) { host.scrollY = top; host.dispatchEvent(new Event("scroll")); },
    grow(height) {
      root.scrollHeight = height;
      observers.filter(item => item.active).forEach(item => item.fn());
      for (const [id, fn] of frames) { frames.delete(id); fn(); }
    }, close() { cleanup?.(); } };
}

for (const destination of ["/companies/123", "/insiders"]) {
  test(`back from ${destination} restores the list after its data arrives`, () => {
    const page = browser();
    page.commit();
    page.scroll(1500);
    page.navigate(destination, "detail");
    // The destination is shorter before the old hook's listener is removed.
    page.root.scrollHeight = 1187;
    page.scroll(587);
    page.commit();
    assert.equal(page.storage.get("iirp.scroll./"), "1500");
    page.navigate("/", "home", "POP");
    page.root.scrollHeight = 600;
    page.scroll(0);
    page.commit();
    page.grow(3600);
    assert.equal(page.host.scrollY, 1500);
    assert.equal(page.storage.get("iirp.scroll./"), "1500");
    page.close();
  });
}

test("a new history entry at the same URL cannot overwrite its predecessor", () => {
  const page = browser();
  page.commit();
  page.scroll(1200);
  page.navigate("/", "replacement");
  page.scroll(0);
  page.close();
  assert.equal(page.storage.get("iirp.scroll./"), "1200");
});
