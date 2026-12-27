import { useMemo } from "react";
import { useLocation } from "react-router-dom";
import { SECTIONS } from "@/features";
import { useReader } from "./access";
import { currentTab, inTopBar, openSections, tabHref } from "./sections";

/** The sections this reader has pages in, and the one the page shown belongs to. */
export function useSections() {
  const reader = useReader();
  const { pathname, search } = useLocation();
  const sections = useMemo(() => openSections(SECTIONS, reader), [reader]);
  return useMemo(() => {
    const params = new URLSearchParams(search);
    return {
      current: currentTab(sections, pathname, params),
      /** The top bar's entries: each leads to its section's first page. */
      entries: sections.filter((section) => inTopBar(section, reader))
        .map((section) => ({ ...section, to: tabHref(section.tabs[0]) })),
      href: (tab: Parameters<typeof tabHref>[0]) => tabHref(tab, pathname, params),
    };
  }, [sections, reader, pathname, search]);
}
