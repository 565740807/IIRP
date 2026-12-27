import { Fragment, createContext, useContext, type ComponentType, type ReactNode } from "react";
import type { Subject } from "./settingsSubjects";

export type PageExtension = ComponentType<{ children: ReactNode }>;
/** A block of the settings; ``subject``: where the settings page shows it, a subject of its own
 * under its label without one. The blocks of one subject stand together, in order. */
export type SettingsSection = { id: string; label: string; order: number; subject?: Subject; render: (close: () => void) => ReactNode };
/** A block about the data; the settings page shows it among them, by ``subject`` as above. */
export type DataSection = { id: string; label: string; order: number; subject?: Subject; content: ReactNode };
/** A block for a page that sums up the day. */
export type DigestSection = Omit<DataSection, "subject">;
/** A block a module adds to the home page: ``"lead"``: over the whole width under the indexes;
 * ``"side"``: a Card beside the page's own. It draws nothing when it has nothing to say, and then
 * takes no room. ``dates``: the kinds of coming dates it lists ("cpi", "earnings"), so that another
 * block leaves them out. */
export type HomeSection = {
  id: string; order: number; place: "lead" | "side"; content: ReactNode; dates?: readonly string[];
};
/** What a module adds to a page of another: the page (named by its path, with the query that tells
 * it apart) shows a button with ``label`` (a message key of the entry) among its own and opens
 * ``content`` in its side pane, so it is laid out for a narrow column. */
export type PagePanel = { page: string; id: string; label: string; order: number; content: ReactNode };
/** ``digest``: blocks a module adds to a page that sums up the day, shown by ``order``; the
 * page leaves no room for a module that is not installed. ``home``: blocks of the home page.
 * ``panels``: what other modules' pages open beside their lists. */
export type PageTools = { header?: ReactNode; home?: HomeSection[]; title?: (pathname: string) => string | undefined; settings?: SettingsSection[]; data?: DataSection[]; digest?: DigestSection[]; panels?: PagePanel[] };
const Tools = createContext<readonly PageTools[]>([]);
export function PageExtensions({ sources, children }: { sources: readonly PageExtension[]; children: ReactNode }) {
  return sources.reduceRight((child, Source, index) => <Source key={index}>{child}</Source>, children);
}
export function PageContribution({ value, children }: { value: PageTools; children: ReactNode }) {
  const previous = useContext(Tools);
  return <Tools.Provider value={[...previous, value]}>{children}</Tools.Provider>;
}
export function usePageTools() { return useContext(Tools); }
/** The installed modules' blocks for a page that sums up the day, in order. */
export function useDigestSections() { return orderedSections(usePageTools().flatMap(tool => tool.digest ?? [])); }
/** What the installed modules add to a page's side pane, in order. */
export function usePagePanels(page: string) {
  return orderedSections(usePageTools().flatMap(tool => tool.panels ?? []).filter(panel => panel.page === page));
}
/** The installed modules' blocks for one place of the home page, in order. */
export function HomeSections({ place }: { place: HomeSection["place"] }) {
  const sections = orderedSections(usePageTools().flatMap(tool => tool.home ?? []));
  return sections.filter(section => section.place === place)
    .map(section => <Fragment key={section.id}>{section.content}</Fragment>);
}
/** The kinds of coming dates some block of the home page lists. */
export function useHomeDates(): ReadonlySet<string> {
  return new Set(usePageTools().flatMap(tool => tool.home ?? []).flatMap(section => section.dates ?? []));
}
export function PageSlot({ name }: { name: "header" }) {
  return usePageTools().map((tool, index) => <Fragment key={index}>{tool[name]}</Fragment>);
}
/** Stable order, with explicit rejection of conflicting section identities. */
export function orderedSections<T extends { id: string; order: number }>(sections: readonly T[]): T[] {
  const seen = new Set<string>();
  for (const section of sections) {
    if (seen.has(section.id)) throw new Error(`extensions.registration_conflict:section:${section.id}`);
    seen.add(section.id);
  }
  return [...sections].sort((a, b) => a.order - b.order);
}
