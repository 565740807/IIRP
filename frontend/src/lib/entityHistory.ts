import { client, unwrapSnapshot, type Schemas } from "@/lib/api-client";
import { rangeParam, rangeQuery, type PageKind, type Range } from "@/lib/insiderPrefs";

type History = Schemas["EntityHistory"];
type Trade = Schemas["InsiderTransaction"];
const PAGE = 200;
const MAX_ROWS = 2000;

/**
 * How long a company's or insider's page reads stay in memory once nothing shows them:
 * opened again within this time, the page shows them at once and reads them again behind them.
 */
export const KEEP_MS = 30 * 60_000;

/** The query key of a page's history, shared by every view that reads the same range. */
export const historyKey = (kind: PageKind, id: string, range: Range) =>
  ["entity", kind, id, rangeParam(range)] as const;

/**
 * Every page of the range in one reading session (the server freezes the index); marked when
 * the first page is a stale block read ahead.
 */
export async function readHistory(kind: PageKind, id: string, range: Range, signal: AbortSignal) {
  const path = kind === "company" ? "/api/v1/companies/{entity_id}" : "/api/v1/people/{entity_id}";
  const base = rangeQuery(range);
  let cursor = "";
  let first: History | null = null;
  let stale = false;
  const items: Trade[] = [];
  do {
    const query = { ...base, limit: PAGE, ...(cursor ? { cursor } : {}) };
    const page = await unwrapSnapshot(client.GET(path,
      { params: { path: { entity_id: id }, query }, signal }));
    if (!first) stale = !!page.snapshotStale;
    first ??= page.data;
    items.push(...page.data.items);
    cursor = page.data.next_cursor ?? "";
  } while (cursor && items.length < MAX_ROWS);
  return { ...first!, items, truncated: !!cursor, ...(stale ? { snapshotStale: true as const } : {}) };
}
