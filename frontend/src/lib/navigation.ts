/** Where a page was opened from (for its back link), and the last opened analysis. */
export function sourceContext(location: { pathname: string; search: string; state: unknown }) {
  return { from: location.pathname + location.search, fromState: location.state };
}

export function sourceHref(state: unknown, fallback: string) {
  const from = (state as { from?: unknown } | null)?.from;
  return typeof from === "string" && from.startsWith("/") && !from.startsWith("//") ? from : fallback;
}

type Origin = { to: string; pathname: string; state: unknown };
const DETAIL_PAGE = /^\/(?:companies|people|transactions|market)\//;

/** The page this one was opened from, with the state that page had then. */
export function sourcePage(state: unknown): Origin | null {
  const to = sourceHref(state, "");
  if (!to) return null;
  const pathname = new URL(to, "http://localhost").pathname;
  return { to, pathname, state: (state as { fromState?: unknown }).fromState };
}

/**
 * The nearest section page (home, Insider, an analysis...) on the way to a detail page,
 * passing over the detail pages opened in between, for the first breadcrumb to return
 * there with its state. Null when the way starts at a detail page or the page was opened
 * directly: its path then starts at Insider.
 */
export function originPage(state: unknown): Origin | null {
  let source = sourcePage(state);
  while (source && DETAIL_PAGE.test(source.pathname)) source = sourcePage(source.state);
  return source;
}

/** The monthly analysis opened with the searched ticker already in its condition box. */
export function searchAnalysisHref(term: string) {
  return `/analysis/monthly?tickers=${encodeURIComponent(term.toUpperCase())}`;
}

const LAST = "iirp.analysis.last";

/**
 * The analysis tab's link: the research last opened there, else the empty page. The monthly and
 * interval pages always open on their default research (SPY and QQQ) and offer the last
 * conditions from there.
 */
export function analysisHref(kind: string) {
  if (kind === "monthly" || kind === "interval") return `/analysis/${kind}`;
  try {
    const value = localStorage.getItem(`${LAST}.${kind}`);
    if (value?.startsWith(`/analysis/${kind}?`)) return value;
  } catch {
    /* Navigation still works when browser storage is disabled. */
  }
  return `/analysis/${kind}`;
}

export function rememberAnalysis(kind: string, search: string) {
  try {
    if (search) localStorage.setItem(`${LAST}.${kind}`, `/analysis/${kind}?${search}`);
    else localStorage.removeItem(`${LAST}.${kind}`);
  } catch {
    /* Optional convenience. */
  }
}
