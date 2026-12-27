/**
 * The page and the result open now (``?id=`` of a study, ``?a=`` of an event analysis). A request
 * that opens its result when it is done keeps this from when it was asked, and opens nothing once
 * the reader has gone to another page or result meanwhile (``stillAt``).
 */
export function askedFrom() {
  const { pathname, search } = window.location;
  const params = new URLSearchParams(search);
  return [pathname, params.get("id"), params.get("a")] as const;
}

/** Results fetched again by themselves: the page moved from the first to the second on its own. */
const replaced = new Map<string, string>();
export function nowShownAs(old: string, next: string) {
  // The newest has no successor, so following them always ends, also when an id comes back.
  replaced.delete(next);
  if (old !== next) replaced.set(old, next);
}

const latest = (id: string | null) => {
  let found = id;
  while (found !== null && replaced.has(found)) found = replaced.get(found)!;
  return found;
};

/** Whether the two ids are one result, before and after it was fetched again. */
export const sameResult = (one: string | null, other: string | null) => latest(one) === latest(other);

/** Whether the reader is where the request was asked: its result fetched again is the same place. */
export function stillAt(from: ReturnType<typeof askedFrom> | undefined) {
  const [page, id, a] = askedFrom();
  return !!from && from[0] === page && sameResult(from[1], id) && sameResult(from[2], a);
}
