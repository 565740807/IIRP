import { useEffect, useMemo, type ReactNode } from "react";
import { useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { client, unwrap, type Schemas } from "@/lib/api-client";
import { decodeMessage } from "@/i18n";

/**
 * The read-only guest entry (the server's ``IIRP_GUEST``). The server refuses every write and
 * every page it does not mark for guests; this only keeps a guest from seeing controls and
 * pages they cannot use. Read once before the first render, so the shell never shows an
 * owner's control and then takes it away.
 */
let guestMode = false;
/** A guest the server knows by their VPN login: they keep their own watchlist and colors. */
let guestIdentity = false;

type AccessRead = () => Promise<{ data?: { guest: boolean; identity?: boolean } }>;

/**
 * The pauses before asking again. The guest entry turns requests away (503) while it serves its
 * most at once, and a page's own files, asked for at the same time, reach that.
 */
const AGAIN_MS = [150, 300, 600, 1_200, 2_400];

/** Reads ``/api/v1/access``; a read never answered renders the owner's shell (the server still refuses). */
export async function loadAccess(read: AccessRead = () => client.GET("/api/v1/access"), pauses = AGAIN_MS) {
  let data: Awaited<ReturnType<AccessRead>>["data"];
  for (const pause of [0, ...pauses]) {
    if (pause) await new Promise((resolve) => setTimeout(resolve, pause));
    data = await read().then((answer) => answer.data, () => undefined);
    if (data) break;
  }
  guestMode = data?.guest === true;
  guestIdentity = guestMode && data?.identity === true;
  return guestMode;
}

/** For tests and the first read: the mode the next render uses. */
export function setGuest(value: boolean, identity = false) {
  guestMode = value;
  guestIdentity = value && identity;
}

/** Whether this page is served by the guest entry; fixed for the page's life. */
export function isGuest() {
  return guestMode;
}

/** ``isGuest`` for components; the mode never changes after the first render. */
export function useGuest() {
  return guestMode;
}

/** Who reads this page, as the sections' tabs are opened (lib/sections). */
export function useReader() {
  return !guestMode ? "owner" as const : guestIdentity ? "sandbox" as const : "guest" as const;
}

/** Renders its children for the owner only. */
export function OwnerOnly({ children }: { children: ReactNode }) {
  return useGuest() ? null : children;
}

/** A guest with an identity: what they save is theirs alone and kept 3 hours (their sandbox). */
export function useSandbox() {
  return guestIdentity;
}

/**
 * Whether this reader saves: a watchlist and display settings of their own, and requests for
 * data. The owner, or a guest with an identity (in their sandbox); a guest without one only reads.
 */
export function useMaySave() {
  return !guestMode || guestIdentity;
}

/** Renders its children for the owner and for a guest who may save (``useMaySave``). */
export function MaySave({ children }: { children: ReactNode }) {
  return useMaySave() ? children : null;
}

export const ACCESS_KEY = ["access"] as const;
/** How often a guest with saved data checks it is still there (it may be cleared early). */
const SANDBOX_POLL_MS = 60_000;
/** The longest a timer waits; a later end is checked again then. */
const LONGEST_TIMER_MS = 6 * 3_600_000;


export type GuestLimits = Schemas["GuestLimitsOutput"];

/**
 * When a guest's saved data is cleared (``expires``, null before their first save) and what
 * they may ask for (``limits``), and whether the owner has paused guests' saving (``paused``);
 * none of them for the owner or a guest without an identity. Read
 * again after every save (``sandboxSaved``), each minute while there is saved data, and when it
 * ends; once it is gone (cleared on time or early) the page reads everything again, as the list,
 * the colors and what features keep for the guest all came from it.
 */
export function useSandboxAccess(): {
  expires: string | null; limits: GuestLimits | null; paused: boolean;
} {
  const sandbox = useSandbox();
  const queryClient = useQueryClient();
  const { data } = useQuery({
    queryKey: ACCESS_KEY,
    enabled: sandbox,
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/access", { signal })),
    staleTime: 30_000,
    refetchInterval: (query) => (query.state.data?.sandbox ? SANDBOX_POLL_MS : false),
  });
  const expires = data?.sandbox?.expires_at ?? null;
  useEffect(() => {
    if (!expires) return;
    const wait = Math.min(Math.max(Date.parse(expires) - Date.now(), 0) + 1_000, LONGEST_TIMER_MS);
    const timer = window.setTimeout(
      () => void queryClient.invalidateQueries({ queryKey: ACCESS_KEY }), wait);
    return () => {
      window.clearTimeout(timer);
      // The data shown came from this sandbox; when it ends or a new one opens, read it again.
      void queryClient.invalidateQueries({ predicate: (query) => query.queryKey[0] !== ACCESS_KEY[0] });
    };
  }, [expires, queryClient]);
  return { expires, limits: data?.limits ?? null, paused: data?.paused === true };
}

/** After a guest's save: the save may have opened their sandbox, or found it cleared. */
export function sandboxSaved(queryClient: QueryClient) {
  if (guestIdentity) void queryClient.invalidateQueries({ queryKey: ACCESS_KEY });
}

/**
 * A page's mark: ``"read"`` opens it to guests; ``"sandbox"`` only to a guest with an identity,
 * whose work on it is their own; without one (or ``"hidden"``) guests see that it is unavailable.
 */
export type GuestAccess = "read" | "sandbox" | "hidden";

export function guestCanOpen(access: GuestAccess | undefined) {
  return access === "read" || (access === "sandbox" && guestIdentity);
}

/**
 * The module contributions a module opened to guests (its ``guest`` export). A contribution
 * that is not opened may read routes the server refuses guests, so a guest's page leaves it out.
 */
const opened = new WeakSet<object>();

export function openToGuests(contribution: object) {
  opened.add(contribution);
}

export const isOpenToGuests = (contribution: object) => opened.has(contribution);

/** The sources a page mounts: all for the owner, only those opened to guests for a guest. */
export function forGuest<T extends object>(sources: readonly T[], guest: boolean): readonly T[] {
  return guest ? sources.filter((source) => opened.has(source)) : sources;
}

export function useGuestSources<T extends object>(sources: readonly T[]): readonly T[] {
  const guest = useGuest();
  return useMemo(() => forGuest(sources, guest), [sources, guest]);
}

/** The server's refusal of a guest (403 ``guest.read_only`` or ``guest.owner_only``). */
export function guestRefused(error: unknown) {
  const failure = error as { status?: number; detail?: unknown } | null;
  return failure?.status === 403 && (decodeMessage(failure.detail)?.code ?? "").startsWith("guest.");
}
