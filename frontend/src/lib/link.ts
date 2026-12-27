import { useCallback } from "react";
import { useLocation, useSearchParams, type NavigateOptions } from "react-router-dom";

type Change = (current: URLSearchParams) => URLSearchParams | null;
type Options = Pick<NavigateOptions, "replace" | "state">;

/** A delayed change belongs to the page it came from. Return null to skip navigation. */
export function changedSearch(pathname: string, address: Pick<Location, "pathname" | "search">, edit: Change) {
  if (address.pathname !== pathname) return null;
  return edit(new URLSearchParams(address.search));
}

/**
 * The router renders a navigation in a transition. A second click can arrive before the
 * first one has rendered, so start each change from the address already in the browser.
 */
export function useLink() {
  const { pathname } = useLocation();
  const [params, setParams] = useSearchParams();
  const change = useCallback((edit: Change, options?: Options) => {
    const next = changedSearch(pathname, window.location, edit);
    if (next !== null) setParams(next, options);
  }, [pathname, setParams]);
  return [params, change] as const;
}
