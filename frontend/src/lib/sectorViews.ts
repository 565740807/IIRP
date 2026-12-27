import type { ComponentType } from "react";

/**
 * A view an optional feature adds to the sectors page (FeatureModule.sectorView): a tab beside the
 * page's own, at ``/sectors?tab=<id>``, named ``ui.nav.tab.sectors_<id>`` (loaded with the entry),
 * and a card in the preview of a chosen sector. Both are drawn with the page's own translations and
 * ``namespace``, and their code (``part``) is loaded with the page, so opening the tab waits for
 * nothing. Without such a feature the address shows the page's first tab.
 */
export type SectorView = {
  id: string;
  /** The tab's place among the market section's (lib/coreSections). */
  order: number;
  namespace: string;
  View: ComponentType;
  Preview?: ComponentType<{ sector: string }>;
};
