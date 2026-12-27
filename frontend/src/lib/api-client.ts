import createClient, { type Middleware } from "openapi-fetch";
import i18n from "@/i18n";
import { decodeMessage, tm, prepareMessages } from "@/i18n";
import type { components, paths } from "@/generated/api";
import { noteServerBuild } from "@/lib/staleBundle";
import { guestRequests } from "@/lib/guestRequests";

/**
 * Typed requests generated from docs/openapi.json. Message codes in response
 * fields are translated where they are shown (tm), so a language switch never
 * needs a refetch. Writes carry the same-origin client header.
 */
const sameOrigin: Middleware = {
  onRequest({ request }) {
    if (request.method !== "GET") request.headers.set("X-IIRP-Client", "web");
    return request;
  },
  // Every answer names the server's frontend build; a newer one offers a refresh.
  onResponse({ response }) {
    noteServerBuild(response.headers.get("X-IIRP-Build"));
  },
};

/**
 * A client for another contract (an optional feature's own), with the same request rules. A
 * guest's write that became a request for work answers once the work is done (``guestRequests``).
 */
export function contractClient<P extends {}>() {
  const typed = createClient<P>({ baseUrl: "" });
  typed.use(sameOrigin, guestRequests);
  return typed;
}

export const client = contractClient<paths>();

export type Schemas = components["schemas"];

export class ApiError extends Error {
  status: number;
  detail: unknown;
  constructor(message: string, status: number, detail: unknown) {
    super(message);
    this.status = status;
    this.detail = detail;
  }
}

/** A value the server's schema refused: its own message, else in words by the kind of refusal
 * (pydantic's text is English only). */
function invalidText(item: { type?: string; msg?: unknown; ctx?: Record<string, unknown> } | null) {
  if (decodeMessage(item?.msg)) return tm(item?.msg);
  const [bound] = Object.values(item?.ctx ?? {});
  if (/^(greater|less)_than(_equal)?$/.test(item?.type ?? "") && ["string", "number"].includes(typeof bound))
    return i18n.t(`ui.error.${item!.type}`, { value: bound });
  if (/^(int|float|decimal)_(parsing|type|from_float)$/.test(item?.type ?? "")) return i18n.t("ui.error.not_a_number");
  // An English reader is told more by pydantic's own text than by "invalid input".
  if (i18n.language?.startsWith("en") && typeof item?.msg === "string" && item.msg) return item.msg;
  return i18n.t("ui.error.invalid_input");
}

function errorText(detail: unknown, status: number) {
  if (typeof detail === "string" || decodeMessage(detail)) return tm(detail);
  if (Array.isArray(detail)) return [...new Set(detail.map(invalidText))].join(i18n.t("format.item_separator"));
  // Without words of its own, a 5xx is the server's or the way to it, never the reader's input.
  return i18n.t(status >= 500 ? "ui.error.server_failed" : "ui.error.request_failed", { status });
}

// A watched company's block read ahead names itself "current", or "stale" while the server
// reads it again; a block read on request has no such header.
const SNAPSHOT = "X-Overview-Snapshot";
/** How soon a stale block read ahead is read again. */
export const STALE_SNAPSHOT_MS = 20_000;
export type Snapshot<T> = T & { snapshotStale?: true };

/** ``unwrap``, marking a stale block read ahead (``snapshotStale``) for its "updating" mark. */
export async function unwrapSnapshot<T>(
  call: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<Snapshot<T>> {
  let stale = false;
  const data = (await unwrap(call.then((result) => {
    stale = result.response.headers.get(SNAPSHOT) === "stale";
    return result;
  }))) as T;
  return (stale ? { ...data, snapshotStale: true as const } : data) as Snapshot<T>;
}

/** A query's interval while it shows a stale block read ahead. */
export const staleSnapshotInterval = (data: { snapshotStale?: true } | undefined) =>
  data?.snapshotStale ? STALE_SNAPSHOT_MS : false;

/** Resolve an openapi-fetch call to its data, or throw a readable ApiError. */
export async function unwrap<T>(
  call: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> {
  let result: { data?: T; error?: unknown; response: Response };
  try {
    result = await call;
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError(i18n.t("ui.error.offline"), 0, error);
  }
  await prepareMessages(result.error ?? result.data);
  if (result.error !== undefined || !result.response.ok) {
    const detail = (result.error as { detail?: unknown } | undefined)?.detail;
    throw new ApiError(errorText(detail, result.response.status), result.response.status, detail);
  }
  return result.data as T;
}
