import { analysisHref } from "./navigation";
import type { Section, SectionTab } from "./sections";

/** The sections every checkout has. */
export const CORE_SECTIONS: readonly Section[] = [
  { key: "home", label: "ui.nav.home", order: 10 },
  { key: "market", label: "ui.nav.market", order: 30 },
  { key: "insiders", label: "ui.nav.insiders", order: 40 },
  // Analyses are started from here: a guest without an identity reads them by link only.
  { key: "research", label: "ui.nav.research", order: 60, guest: "sandbox" },
];

/** A view of the sectors page, by its ``tab``s (none: the performance); from another of its views the
 * level, sector and years stay, and in one of its own forms its link stays where it is. */
export function sectorTab(key: string, order: number, tabs: readonly string[] = [], head?: SectionTab["head"]): SectionTab {
  return {
    section: "market", key: `sectors_${key}`, label: `ui.nav.tab.sectors_${key}`, order,
    path: "/sectors", query: tabs.length ? { tab: tabs } : undefined, guest: "read", head,
    to: (pathname, search) => {
      const next = new URLSearchParams(pathname === "/sectors" ? search : undefined);
      if (!tabs.length) next.delete("tab");
      else if (!tabs.includes(next.get("tab") ?? "")) next.set("tab", tabs[0]);
      const query = next.toString();
      return query ? `/sectors?${query}` : "/sectors";
    },
  };
}

/** An analysis page; its link opens the research last opened there. */
function analysisTab(kind: string, order: number, head?: SectionTab["head"]): SectionTab {
  return { section: "research", key: kind, label: `ui.nav.tab.${kind}`, order,
    path: `/analysis/${kind}`, guest: "read", head, to: () => analysisHref(kind) };
}

export const CORE_TABS: readonly SectionTab[] = [
  { section: "home", key: "home", label: "ui.nav.home", order: 10, path: "/", guest: "read", head: "own" },
  sectorTab("performance", 10, [], "own"),
  sectorTab("rotation", 20, ["rotation", "interval"], "own"),
  sectorTab("calendar", 80, ["calendar"], "own"),
  { section: "insiders", key: "insiders_latest", label: "ui.nav.tab.insiders_latest", order: 10, path: "/insiders/latest", guest: "read", head: "own" },
  { section: "insiders", key: "insiders", label: "ui.nav.tab.insiders", order: 20, path: "/insiders", guest: "read", head: "own" },
  analysisTab("monthly", 10, "own"),
  analysisTab("interval", 20, "own"),
  analysisTab("earnings", 30, "own"),
  analysisTab("events", 40, "own"),
  analysisTab("calendar", 50, "own"),
];
