import type { Schemas } from "@/lib/api-client";

type Today = Schemas["ProvisionalToday"];
type WithToday = { today?: Today | null };
type Fresh = { expired?: boolean; superseded?: boolean } | null | undefined;
type Study = { id: string; freshness?: Fresh };

/** A read of a study with today: ``refreshing`` while it stands in for a read waiting for a quote. */
export type Held<T> = T & { refreshing?: boolean };

// Whether a read is waiting for a quote that is on its way (or is due) rather than unable to use one.
const awaiting = (today: Today | null | undefined) =>
  today?.status === "waiting" || (today?.status === "unavailable" && today.reason === "stale");

// Whether a read includes today without a benchmark or sector comparison whose quote is on its way.
const pending = (today: Today | null | undefined) =>
  today?.status === "included" && !!today.references_pending;

// While a quote is awaited: the server's pace for a fetch on its way (3 s, or its retry time),
// else at most 10 seconds (the chart's quote refreshes within seconds).
const awaitedPace = (today: Today) =>
  today.status === "unavailable" ? Math.min(today.refresh_seconds, 10) : today.refresh_seconds;

/**
 * The read to show after a new read of the same study with today included. While the new
 * read waits for a quote (or finds the saved one out of date), the last read that included
 * today stays, with its quote time, marked as refreshing: the numbers never fall back to
 * completed sessions in between. So does a last read with every comparison while the new one
 * lacks one whose reference quote is on its way. Not past its ``hold_until`` (twice the quote
 * interval after its snapshot was fetched): then the new read shows what it has. Any other
 * answer replaces it.
 */
export function holdToday<T extends WithToday>(
  previous: Held<T> | undefined, next: T, at = Date.now(),
): Held<T> {
  const held = previous?.today;
  const shown = pending(next.today) ? { ...next, refreshing: true } : next;
  const keep = awaiting(next.today) || (pending(next.today) && !pending(held));
  if (!keep || held?.status !== "included") return shown;
  if (held.hold_until && Date.parse(held.hold_until) <= at) return shown;
  const today = { ...held, refresh_seconds: awaitedPace(next.today!) };
  return { ...previous!, today, refreshing: true };
}

/** How often a study with today is read again: sooner while a quote is awaited. */
export function todayPoll(data: Held<WithToday> | undefined, hidden: boolean): number | false {
  const today = data?.today;
  if (hidden || !today) return false;
  const seconds = !data.refreshing && awaiting(today) ? awaitedPace(today) : today.refresh_seconds;
  return seconds * 1000;
}

const replaced = (fresh: Fresh) => !!(fresh?.expired || fresh?.superseded);

/**
 * The saved read of a study once a read of it with today finds it replaced (superseded by a
 * newly saved session, or expired) and the saved read does not say so yet: the saved read
 * with that freshness, so the page fetches the study again the way it does when opened.
 * ``undefined`` otherwise, so a replaced study is followed once.
 */
export function followToday<T extends Study>(saved: T | undefined, today: Study | undefined): T | undefined {
  if (!saved || !today || today.id !== saved.id) return undefined;
  if (!replaced(today.freshness) || replaced(saved.freshness)) return undefined;
  return { ...saved, freshness: { ...saved.freshness, ...today.freshness } } as T;
}
