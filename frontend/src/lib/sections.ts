import type { GuestAccess } from "./access";

/**
 * The application's sections: the top bar's entries and the pages under each. The application
 * brings home, market, insiders and research; a feature adds pages to any of them or declares a
 * section of its own (``Feature.sections``, ``Feature.tabs``). A section without a page the
 * reader may open is not shown, so a checkout without a feature has no empty place for it.
 */
export type Section = {
  key: string;
  /** Its name, a message key loaded with the entry. */
  label: string;
  /** Its place in the top bar: home 10, market 30, insiders 40, research 60. */
  order: number;
  /** ``"sandbox"``: a guest without an identity has no entry in the top bar, though the pages
   * they were given a link to open and show their tabs. */
  guest?: "sandbox";
};

export type SectionTab = {
  /** The section's key. */
  section: string;
  key: string;
  /** Its name beside the section's other pages, a message key loaded with the entry. */
  label: string;
  order: number;
  /** The page, and the parameters that tell it from others on the same path; with several values
   * the page has a form for each, and its link leads to the first. */
  path: string;
  query?: Readonly<Record<string, string | readonly string[]>>;
  /** Pages under ``path`` that keep the section's head above them (route patterns, "/a/:id");
   * other pages under it (a trade, a run) highlight the section only. */
  also?: readonly string[];
  /** Where its link leads, when not simply the page: given the address the reader is at. */
  to?: (pathname: string, search: URLSearchParams) => string;
  /** Who else than the owner may open it; a feature's tab follows its page's route unless said. */
  guest?: GuestAccess;
  /** ``"own"``: the page draws ``SectionHead`` itself, with its own actions; ``"none"``: the
   * page has no head. */
  head?: "own" | "none";
};

export type SectionTabs = Section & { tabs: readonly SectionTab[] };
export type Reader = "owner" | "sandbox" | "guest";

const queryOf = (tab: SectionTab) => new URLSearchParams(Object.entries(tab.query ?? {})
  .map(([key, value]): [string, string] => [key, [value].flat()[0]]));
const trim = (path: string) => path.replace(/\/+$/, "") || "/";

/** Every section with its tabs, in their orders. Fails on what contradicts itself. */
export function sectionsOf(sections: readonly Section[], tabs: readonly SectionTab[]): SectionTabs[] {
  const conflict = (kind: string, key: string) => {
    throw new Error(`extensions.registration_conflict:${kind}:${key}`);
  };
  const known = new Map<string, Section>();
  for (const section of sections) {
    const same = known.get(section.key);
    // Several features may share a section; they must agree on what it is.
    if (same && (same.label !== section.label || same.order !== section.order || same.guest !== section.guest)) {
      conflict("section", section.key);
    }
    if (!same && [...known.values()].some((other) => other.order === section.order)) {
      conflict("sectionOrder", String(section.order));
    }
    known.set(section.key, same ?? section);
  }
  const keys = new Set<string>();
  const places = new Set<string>();
  const addresses = new Set<string>();
  for (const tab of tabs) {
    if (!known.has(tab.section)) throw new Error(`extensions.section_unknown:${tab.section}:${tab.key}`);
    const place = `${tab.section}:${tab.order}`;
    const address = `${trim(tab.path).toLowerCase()}?${queryOf(tab)}`;
    if (keys.has(tab.key)) conflict("tab", tab.key);
    if (places.has(place)) conflict("tabOrder", place);
    if (addresses.has(address)) conflict("tabPath", address);
    keys.add(tab.key);
    places.add(place);
    addresses.add(address);
  }
  return [...known.values()].sort((a, b) => a.order - b.order).map((section) => ({
    ...section,
    tabs: tabs.filter((tab) => tab.section === section.key).sort((a, b) => a.order - b.order),
  }));
}

const opens = (tab: SectionTab, reader: Reader) => reader === "owner" || tab.guest === "read"
  || (tab.guest === "sandbox" && reader === "sandbox");

/** The sections with the pages this reader may open; without one, no section. */
export function openSections(sections: readonly SectionTabs[], reader: Reader): SectionTabs[] {
  return sections.map((section) => ({ ...section, tabs: section.tabs.filter((tab) => opens(tab, reader)) }))
    .filter((section) => section.tabs.length > 0);
}

/** Whether the top bar shows this section to the reader. */
export function inTopBar(section: Section, reader: Reader) {
  return section.guest !== "sandbox" || reader !== "guest";
}

const under = (pathname: string, path: string) =>
  path === "/" ? pathname === "/" : pathname === path || pathname.startsWith(`${path}/`);

/** Whether an address is the page of a route pattern ("/a/:id"). */
function matches(pathname: string, pattern: string) {
  const [is, wanted] = [pathname.split("/"), pattern.split("/")];
  return is.length === wanted.length
    && wanted.every((part, index) => part.startsWith(":") ? !!is[index] : part === is[index]);
}

/**
 * The section and page an address belongs to: the longest path, then the most parameters met.
 * ``head``: whether the address shows the section's head (the page itself or one of ``also``).
 */
export function currentTab(sections: readonly SectionTabs[], address: string, search: URLSearchParams) {
  const pathname = trim(address);
  let found: { section: SectionTabs; tab: SectionTab; weight: number } | null = null;
  for (const section of sections) {
    for (const tab of section.tabs) {
      const query = Object.entries(tab.query ?? {});
      if (!under(pathname, tab.path) || !query.every(([key, value]) => [value].flat().includes(search.get(key) ?? ""))) continue;
      const weight = tab.path.length * 100 + query.length;
      if (!found || weight > found.weight) found = { section, tab, weight };
    }
  }
  if (!found) return null;
  const { section, tab } = found;
  const head = tab.head !== "none"
    && (pathname === trim(tab.path) || !!tab.also?.some((pattern) => matches(pathname, pattern)));
  return { section, tab, head };
}

/** The address of a tab's page, for its link. */
export function tabHref(tab: SectionTab, pathname = "", search = new URLSearchParams()) {
  if (tab.to) return tab.to(pathname, search);
  const query = queryOf(tab).toString();
  return query ? `${tab.path}?${query}` : tab.path;
}
