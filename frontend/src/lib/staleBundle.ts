/**
 * Recovery for a tab that still runs the code from before an update. The build is named
 * by the entry script that index.html loads (`assets/index-<hash>.js`); the server sends
 * the same name for its current build in `X-IIRP-Build`.
 *
 * A chunk that fails to load reloads the page only once the server answers and confirms
 * the update: it names another build, or the chunk itself is gone (404). An unreachable
 * server or a single dropped request shows the refresh prompt instead. The marker in
 * session storage allows one reload per build and none within a minute of the last one,
 * so a chunk still missing after the reload, or two builds served in turn, cannot loop.
 */

const RELOADED = "iirp.stale-reload";

/** The build this document runs, or null outside a production build (the dev server). */
export function loadedBuild(doc: Pick<Document, "querySelector"> = document): string | null {
  const src = doc.querySelector<HTMLScriptElement>('script[type="module"][src*="/assets/"]')?.src;
  return src ? new URL(src).pathname.replace(/^\//, "") : null;
}

/** What Chromium, Firefox, Safari and Vite report for a missing script or style chunk. */
const CHUNK_ERRORS = [
  /Failed to fetch dynamically imported module/i,
  /error loading dynamically imported module/i,
  /Importing a module script failed/i,
  /Unable to preload CSS/i,
];

export function isChunkLoadError(error: unknown): boolean {
  const message = error instanceof Error ? error.message : String(error ?? "");
  return CHUNK_ERRORS.some((pattern) => pattern.test(message));
}

type Storage = Pick<globalThis.Storage, "getItem" | "setItem">;

/** No automatic reload within this long of the last one, whatever the build. */
export const RELOAD_PAUSE_MS = 60_000;

function lastReload(store: Storage): { build?: unknown; at?: unknown } {
  const saved = store.getItem(RELOADED);
  if (!saved) return {};
  try {
    return JSON.parse(saved) ?? {};
  } catch {
    return { build: saved };
  }
}

/**
 * Reload once for this build. False when it already reloaded for this build or less than
 * a minute ago, when the build is unknown, or when session storage is unavailable
 * (without the marker a reload could repeat).
 */
export function reloadOnce(
  build: string | null,
  storage: () => Storage,
  reload: () => void,
  now = Date.now(),
): boolean {
  if (!build) return false;
  try {
    const store = storage();
    const last = lastReload(store);
    if (last.build === build) return false;
    if (typeof last.at === "number" && Math.abs(now - last.at) < RELOAD_PAUSE_MS) return false;
    store.setItem(RELOADED, JSON.stringify({ build, at: now }));
  } catch {
    return false;
  }
  reload();
  return true;
}

/** The chunk an error names (Chromium, Firefox and Vite's style preload do), if any. */
export function chunkUrl(error: unknown): string | null {
  const message = error instanceof Error ? error.message : String(error ?? "");
  return message.match(/(?:https?:\/\/[^\s'"]+|\/assets\/[^\s'"]+)\.(?:m?js|css)\b/)?.[0] ?? null;
}

/** A small API answer that names the server's build; any status proves the server is up. */
const PROBE = "/api/v1/diagnostics/policy";
const PROBE_TIMEOUT_MS = 5_000;

/**
 * Whether the server confirms an update for a chunk that failed to load: it answers with
 * another build, or the chunk is gone. False when it cannot be reached.
 */
export async function updateConfirmed(
  error: unknown,
  ask: (url: string, method: "GET" | "HEAD") => Promise<Response> = (url, method) =>
    fetch(url, { method, cache: "no-store", signal: AbortSignal.timeout(PROBE_TIMEOUT_MS) }),
  loaded = loadedBuild(),
): Promise<boolean> {
  try {
    noteServerBuild((await ask(PROBE, "GET")).headers.get("X-IIRP-Build"));
    if (newerBuild(loaded)) return true;
    const chunk = chunkUrl(error);
    return chunk != null && (await ask(chunk, "HEAD")).status === 404;
  } catch {
    return false;
  }
}

/** What a chunk that failed to load comes to once the server has been asked. */
export type ChunkRecovery = "reloading" | "updated" | "failed";

let reloading = false;
let checking: Promise<ChunkRecovery> | null = null;

async function checkChunk(error: unknown): Promise<ChunkRecovery> {
  if (!(await updateConfirmed(error))) return "failed";
  reloading = reloadOnce(
    loadedBuild(), () => window.sessionStorage, () => window.location.reload(),
  );
  return reloading ? "reloading" : "updated";
}

/**
 * Reload the page for a chunk an update removed; otherwise say whether the prompt should
 * call the failure an update. Null for an error that is not a failed chunk load.
 */
export function recoverChunk(error: unknown): Promise<ChunkRecovery> | null {
  if (!isChunkLoadError(error)) return null;
  if (reloading) return Promise.resolve("reloading");
  // Vite's event and the error boundary report the same failure: ask the server once.
  checking ??= checkChunk(error).finally(() => { checking = null; });
  return checking;
}

/** True while the page is reloading for a missing chunk: nothing needs to be shown. */
export function reloadPending() {
  return reloading;
}

/**
 * Vite reports a failed dynamic import (and its preloaded styles) with `vite:preloadError`.
 * The event is left uncancelled (a cancelled import resolves to undefined), so the error
 * reaches the code that asked for the chunk and the nearest error boundary shows nothing
 * while the server is asked and the page reloads, or the prompt when it does not.
 */
export function listenForStaleChunks(target: Window = window) {
  target.addEventListener("vite:preloadError", (event) => {
    void recoverChunk((event as Event & { payload?: unknown }).payload);
  });
}

let serverBuild: string | null = null;
const listeners = new Set<() => void>();

/** Record the build named by a response; listeners run when it first differs. */
export function noteServerBuild(build: string | null) {
  if (!build || build === serverBuild) return;
  serverBuild = build;
  for (const listener of listeners) listener();
}

export function subscribeServerBuild(listener: () => void) {
  listeners.add(listener);
  return () => void listeners.delete(listener);
}

/** True once the server reports a build other than the one this document loaded. */
export function newerBuild(loaded: string | null = loadedBuild()): boolean {
  return loaded != null && serverBuild != null && serverBuild !== loaded;
}
