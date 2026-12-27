import type { ReactNode } from "react";
import { useGuest } from "@/lib/access";
import { orderedSections, usePageTools, type SettingsSection } from "@/lib/pageExtensions";
import { WatchlistSection } from "@/components/watchlist/WatchlistSection";
import { Appearance } from "./Appearance";
import { Colors } from "./Colors";
import { MarketStrip } from "./MarketStrip";

/** The reader's own settings that every checkout has. */
const CORE: SettingsSection[] = [
  { id: "display", label: "ui.settings.tab.display", order: 0, render: () => <><Appearance /><Colors /><MarketStrip /></> },
  { id: "watchlist", label: "ui.settings.tab.watchlist", order: 10, render: (close) => <WatchlistSection close={close} /> },
];

/** The reader's settings, the installed modules' among them; a guest keeps their colors and market strip only. */
export function useSettingsSections() {
  const own = usePageTools().flatMap((tool) => tool.settings ?? []);
  return useGuest() ? CORE.slice(0, 1) : orderedSections([...CORE, ...own]);
}

/** One block of the settings page or window, with the anchor that leads to it. */
export function SettingsBlock({ id, children }: { id?: string; children: ReactNode }) {
  return (
    <div id={id} tabIndex={id ? -1 : undefined} data-settings-block={id}
      className={"flex min-w-0 scroll-mt-[calc(var(--bar-height,3.5rem)+1rem)] flex-col gap-blocks rounded-block "
        + "outline-none empty:hidden data-[highlight]:ring-2 data-[highlight]:ring-primary"}>
      {children}
    </div>
  );
}
