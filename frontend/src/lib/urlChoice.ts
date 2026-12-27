/**
 * One display choice kept in the page link (a tab, "focus / all"): read with a
 * fallback for unknown values, written only when it differs from the default
 * so the plain link stays short.
 */
export function choiceFrom<T extends string>(params: URLSearchParams, name: string, options: readonly T[], fallback: T): T {
  const value = params.get(name);
  return value != null && (options as readonly string[]).includes(value) ? (value as T) : fallback;
}

export function withChoice(params: URLSearchParams, name: string, value: string, fallback: string) {
  return withLinked(params, name, linkedValue(value, fallback));
}

/**
 * The value a link states for a choice: none for the default, unless the
 * browser remembers a different choice that would then take its place.
 */
export function linkedValue(value: string, fallback: string, remembered: string | null = null) {
  return value === fallback && (remembered ?? fallback) === fallback ? null : value;
}

/** ``params`` with ``name`` set to ``value``, or without it for null. */
export function withLinked(params: URLSearchParams, name: string, value: string | null) {
  const next = new URLSearchParams(params);
  if (value === null) next.delete(name);
  else next.set(name, value);
  return next;
}
