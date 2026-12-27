import { createElement, lazy, useState, type ComponentType } from "react";
import { matchPath } from "react-router-dom";

/**
 * Code loaded on demand, and ahead for the page about to show. React holds back what replaces a
 * drawn Suspense placeholder until 300 ms after the last placeholder came, however soon the code
 * arrives, and a page starts its reads only once it is drawn: a page whose parts are each loaded
 * when first drawn waits that long at every level. A part loaded before it is drawn has no
 * placeholder at all.
 */
type Place = {
  /**
   * The pages whose first screen holds the part, as route patterns; "?tab=news" after one names
   * a tab of the page, "?tab=" the page opened without one. Without it any tab counts.
   */
  at: readonly string[];
  /** The translations the part is drawn with, loaded with it. */
  namespaces?: readonly string[];
  /** Other parts drawn with it, whose code is loaded with its own (one that fails is loaded, and
   * its failure shown, when it is drawn). */
  beside?: () => readonly unknown[];
  /** Loaded with the page, but the first render does not wait for it (a mark in the shell). */
  aside?: boolean;
};
type Listed = Place & { load: () => Promise<unknown> };

const listed: Listed[] = [];
const loads = new WeakMap<object, Listed["load"]>();
const leads: { from: string; to: Address }[] = [];

/** ``load``'s component, drawn at once when loaded ahead (``preloadPage``), else through
 * Suspense as ``React.lazy``. */
export function part<P extends object>(load: () => Promise<ComponentType<P>>,
  place: Place): ComponentType<P> {
  let loaded: ComponentType<P> | null = null;
  const read = () => Promise.all([load(), ...(place.beside?.() ?? []).map((other) =>
    loads.get(other as object)?.().catch(() => undefined))]).then(([component]) => {
    loaded = component;
    return { default: component };
  });
  const Later = lazy(read);
  function Part(props: P) {
    // Chosen once: another component in its place would start the part over.
    const [Shown] = useState<ComponentType<P>>(() => loaded ?? Later);
    return createElement(Shown, props);
  }
  const ahead = () => loaded ? Promise.resolve() : read();
  listed.push({ ...place, load: ahead });
  loads.set(Part, ahead);
  return Part;
}

export type Address = { pathname: string; search: string };

/** Whether a page's address is one of a part's places. ``own``: a page is listed under the very
 * address ("/insiders/latest"), so a place with a parameter there ("/insiders/:id") is another page's;
 * what stands on every page ("/*") still does. */
export function placed(at: readonly string[], { pathname, search }: Address, own = false) {
  const tab = new URLSearchParams(search).get("tab") ?? "";
  return at.some((place) => {
    const [path, wanted] = place.split("?tab=");
    return !!matchPath(path, pathname) && (wanted === undefined || wanted === tab)
      && (!own || path === pathname || path.endsWith("*"));
  });
}

function partsOf(address: Address): Listed[] {
  const own = listed.some(({ at }) => at.some((place) => place.split("?")[0] === address.pathname));
  const parts = listed.filter(({ at }) => placed(at, address, own));
  const next = own ? undefined : leads.find(({ from }) => matchPath(from, address.pathname));
  return next ? [...parts, ...partsOf(next.to).map((one) => ({ ...one, aside: true }))] : parts;
}

/** An address that only finds the page to go on to: what that page's first screen needs is loaded
 * beside it, and nothing waits for it. */
export function leadsTo(from: string, to: Address) {
  leads.push({ from, to });
}

/** The translations of an address's first screen beside the shell's own. */
export const pageNamespaces = (address: Address) =>
  [...new Set(partsOf(address).flatMap(({ namespaces }) => namespaces ?? []))];

/** Loads the code of an address's first screen, until all but the parts aside have come; a part
 * that fails is loaded, and its failure shown, when it is drawn. */
export async function preloadPage(address: Address, begun = new Set<Listed["load"]>()): Promise<void> {
  await Promise.all(partsOf(address).filter(({ load }) => !begun.has(load)).map(({ load, aside }) => {
    begun.add(load);
    // A page's code may list parts of its own.
    const loading = load().then(() => preloadPage(address, begun), () => undefined);
    return aside ? undefined : loading;
  }));
}
