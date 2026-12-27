import { useMemo, type ReactNode } from "react";
import { EntityContribution, type EntityIdentity, type LayerPoint } from "@/lib/entityExtensions";
import type { MarketNote } from "@/lib/marketNotes";

// Where a test stores what the module adds, in the page's session storage.
const KEY = "iirp.e2e.market";

type Stored = { label: string; points: LayerPoint[] };

function stored(): Stored | null {
  try {
    return JSON.parse(sessionStorage.getItem(KEY) ?? "null");
  } catch {
    return null;
  }
}

/**
 * Additions to a market instrument's page for the browser suite, built only into its own
 * run: once a test stored ``iirp.e2e.market``, a labeled layer of its points over the chart,
 * a note in the chart's header and a section under the chart, each naming the instrument;
 * otherwise nothing, as a module left out of a checkout.
 */
export function entityExtension({ entity, children }: { entity: EntityIdentity; children: ReactNode }) {
  const value = useMemo(() => {
    const probe = entity.kind === "market" ? stored() : null;
    return probe ? {
      chartLayers: [{ id: "e2e-market", label: probe.label, points: probe.points }],
      chartNote: <span data-e2e-market-note={entity.id} />,
      sections: <section data-e2e-market-section={entity.id} data-ready={String(entity.ready)} />,
    } : {};
  }, [entity.kind, entity.id, entity.ready]);
  return <EntityContribution value={value}>{children}</EntityContribution>;
}

/** A line about the given codes while a test stored ``iirp.e2e.market``. */
export const marketNote: MarketNote = {
  id: "e2e-market", order: 0,
  Note: ({ symbols, compact, inline }) => stored()
    ? <span data-e2e-market-line={symbols.join(",")} data-compact={String(!!compact)} data-inline={String(!!inline)} />
    : null,
};
