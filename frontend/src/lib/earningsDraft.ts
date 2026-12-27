import type { EventItem } from "@/lib/events";

/** Pairing comes from original provider records, never from an edited date. */
export function draftKey(row: EventItem, aliases: Map<string, string>) {
  const keys = row.source_keys?.length ? row.source_keys : [row.accession ?? `${row.ticker}:${row.date_source}:${row.date}`];
  const key = keys.map((id) => aliases.get(id)).find(Boolean) ?? keys[0];
  const previous = new Set(keys.map((id) => aliases.get(id)).filter(Boolean));
  for (const [id, value] of aliases) if (previous.has(value)) aliases.set(id, key);
  keys.forEach((id) => aliases.set(id, key));
  return key;
}


export type DraftEdit = { key: string; change: Partial<EventItem> };

export function draftChanges(key: string, edits: DraftEdit[], aliases: Map<string, string>) {
  return edits.filter((edit) => (aliases.get(edit.key) ?? edit.key) === key).reduce<Partial<EventItem>>((result, { change }) => ({
    ...result, ...change, ...(change.earnings ? { earnings: { ...result.earnings, ...change.earnings } } : {}),
  }), {});
}

/**
 * Existing uncertainty and notes survive when the manual session agrees again.
 * A conflict notice holds the user's note once; the server limits that note alone.
 */
export function applyDraft(row: EventItem, changes?: Partial<EventItem>): EventItem {
  const edited = { ...row, ...changes, ...(changes?.earnings ? { earnings: { ...row.earnings, ...changes.earnings } } : {}) };
  const timing = row.source_timing ?? (row.header_status === "verified" ? row : null);
  let original = timing ? { session: timing.session, time: timing.announced_at?.slice(11, 16) ?? "" } : null;
  let note = row.note;
  let uncertain = row.uncertain;
  if (row.note?.startsWith('{"code":')) {
    try {
      const saved = JSON.parse(row.note);
      if (saved.code === "events.dates.manual_session_conflict") {
        const session = saved.params?.session?.code?.replace("ui.events.session.", "");
        if (["before_open", "during", "after_close"].includes(session)) {
          if (!row.source_timing) original = { session, time: saved.params.time ?? "" };
          note = saved.params.original_note?.params?.note ?? null;
          uncertain = saved.params.original_uncertain ?? false;
        }
      }
    } catch { /* Ordinary notes are preserved. */ }
  }
  if (!changes?.session || !original || original.session === "unknown") return edited;
  edited.note = note;
  edited.uncertain = uncertain;
  if (changes.session !== original.session) {
    edited.uncertain = true;
    edited.note = JSON.stringify({ code: "events.dates.manual_session_conflict", params: {
      session: { code: `ui.events.session.${original.session}`, params: {} }, time: original.time,
      original_note: note ? { code: "events.dates.original_note", params: { note } } : "",
      original_uncertain: uncertain ?? false,
    } });
  }
  return edited;
}
