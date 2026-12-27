import { useSyncExternalStore } from "react";
import type { Middleware } from "openapi-fetch";

/**
 * A guest's write that asks for work (fetch prices, look up SEC, update now) is kept as a
 * request the owner's worker carries out after the owner's own work (``iirp.guest.requests``):
 * the server answers 202 naming it in this header. The client waits here until it is done and
 * then answers the call as the owner's route would have (the request's ``reply``), or with the
 * reason it was refused or failed. Callers do not change: their pending state is the wait.
 */
const HEADER = "X-IIRP-Guest-Request";
const OPEN = new Set(["queued", "running"]);
const FIRST_LOOK_MS = 500;
const LONGEST_LOOK_MS = 3_000;
/** So many looks in a row may fail (about half a minute) before the wait gives up. */
const MISSED_MOST = 10;
const FAILED = '{"code":"guest.request_failed","params":{}}';

type RequestState = { id: string; status: string; message?: unknown; reply?: unknown };

/** The guest's requests still waiting or running, by id, for the top bar's count. */
const waiting = new Set<string>();
const listeners = new Set<() => void>();

function note(id: string, open: boolean) {
  if (open === waiting.has(id)) return;
  if (open) waiting.add(id);
  else waiting.delete(id);
  for (const listener of listeners) listener();
}

/** How many of this page's requests for work are on their way. */
export function useGuestRequestsWaiting() {
  return useSyncExternalStore((listener) => {
    listeners.add(listener);
    return () => void listeners.delete(listener);
  }, () => waiting.size);
}

function pause(ms: number, signal: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    if (signal.aborted) return reject(signal.reason);
    const timer = window.setTimeout(resolve, ms);
    signal.addEventListener("abort", () => {
      window.clearTimeout(timer);
      reject(signal.reason);
    }, { once: true });
  });
}

const json = (body: unknown, status: number) => new Response(JSON.stringify(body ?? null),
  { status, headers: { "Content-Type": "application/json" } });

/** Waits for a request to end; its reply as a 200, or its reason as a 409 refusal. */
async function settle(first: RequestState, signal: AbortSignal): Promise<Response> {
  // Counted and read by the id the 202 named, whatever each reading says.
  const { id } = first;
  const path = `/api/v1/guest/requests/${encodeURIComponent(id)}`;
  let state = first;
  let wait = FIRST_LOOK_MS;
  let missed = 0;
  try {
    while (OPEN.has(state.status)) {
      note(id, true);
      await pause(wait, signal);
      wait = Math.min(wait * 2, LONGEST_LOOK_MS);
      const answer = await fetch(path, { signal }).catch((error: unknown) => {
        if (signal.aborted || missed >= MISSED_MOST) throw error;
        return null;
      });
      // The work goes on while the server is busy or restarts: only a lasting failure ends the wait.
      if (!answer || (answer.status >= 500 && missed < MISSED_MOST)) {
        missed += 1;
        continue;
      }
      if (!answer.ok) return answer;
      missed = 0;
      state = await answer.json() as RequestState;
    }
  } finally {
    note(id, false);
  }
  if (state.status === "done") return json(state.reply, 200);
  return json({ detail: state.message ?? FAILED }, 409);
}

export const guestRequests: Middleware = {
  async onResponse({ request, response }) {
    if (response.status !== 202 || !response.headers.get(HEADER)) return undefined;
    return settle(await response.json() as RequestState, request.signal);
  },
};
