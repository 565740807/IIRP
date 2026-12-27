import { useRef } from "react";
import type { QueryKey } from "@tanstack/react-query";

type Part = Record<string, unknown>;
const isPart = (value: unknown): value is Part =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/**
 * ``placeholderData`` that keeps the last answer on screen while the next one loads, when their
 * keys differ in nothing but ``changing``: places in the key (from its end when negative), or the
 * names of fields of a filter in it. Everything else, also a part added later, starts empty, so
 * that nothing of one stock ever shows under the next one's name.
 *
 * What is kept is still the last answer: a label beside it names what was asked for that
 * (``useAskedFor``), or what the answer itself says it is.
 */
export function keepAcross(queryKey: QueryKey, ...changing: (number | string)[]) {
  const free = changing.map((at) => typeof at === "number" && at < 0 ? queryKey.length + at : at);
  const same = (one: unknown, other: unknown): boolean => {
    if (!isPart(one) || !isPart(other)) return JSON.stringify(one) === JSON.stringify(other);
    return Object.keys({ ...one, ...other })
      .every((name) => free.includes(name) || same(one[name], other[name]));
  };
  return <T>(previous: T | undefined, query?: { queryKey: QueryKey }) => {
    if (!query) return undefined;
    const last = query.queryKey;
    const places = Array.from({ length: Math.max(last.length, queryKey.length) }, (_, place) => place);
    return places.every((place) => free.includes(place) || same(last[place], queryKey[place]))
      ? previous : undefined;
  };
}

/** ``asked`` as it was for the answer on screen, for a label beside numbers kept from the last read. */
export function useAskedFor<T>(read: { data?: unknown; isPlaceholderData: boolean }, asked: T): T {
  const shown = useRef(asked);
  if (read.data === undefined || !read.isPlaceholderData) shown.current = asked;
  return shown.current;
}
