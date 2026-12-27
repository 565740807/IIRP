import { Fragment, createContext, useContext, type ComponentType, type ReactNode } from "react";
import type { Schemas } from "./api-client";
import { useGuestSources } from "./access";
/** A source may label its own kind; the label key is ui.search.kind.<kind>. */
export type SearchItem = Omit<Schemas["SearchItem"], "kind"> & { kind: string };
export type SearchTools = { items?: SearchItem[]; pending?: boolean; error?: Error | null; action?: (item: SearchItem) => ReactNode };
export type SearchExtension = ComponentType<{ term: string; children: ReactNode }>;
const Tools = createContext<readonly SearchTools[]>([]);
export function SearchExtensions({ sources, term, children }: { sources: readonly SearchExtension[]; term: string; children: ReactNode }) {
  return useGuestSources(sources).reduceRight((child, Source, index) => <Source key={index} term={term}>{child}</Source>, children);
}
export function SearchContribution({ value, children }: { value: SearchTools; children: ReactNode }) {
  const previous = useContext(Tools);
  return <Tools.Provider value={[...previous, value]}>{children}</Tools.Provider>;
}
export function useSearchTools() { return useContext(Tools); }
export function SearchAction({ item }: { item: SearchItem }) {
  return useSearchTools().map((tool, index) => <Fragment key={index}>{tool.action?.(item)}</Fragment>);
}
