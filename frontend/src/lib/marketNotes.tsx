import type { ComponentType } from "react";
import { useGuestSources } from "./access";

/**
 * A short line about the market from an optional feature, for the pages that sum up an
 * instrument or the market as a whole. ``Note`` speaks of the given codes (^GSPC, ^NDX)
 * and renders nothing when it has nothing to say of them; ``compact`` asks for the
 * shortest form, for a block among others; ``inline`` for items in a running line (each item
 * its own link, no block around them).
 */
export type MarketNote = {
  id: string;
  order: number;
  Note: ComponentType<{ symbols: readonly string[]; compact?: boolean; inline?: boolean }>;
};

/** The lines of the installed features in their order (a guest's: those opened to guests); without any, nothing at all. */
export function MarketNotes({ sources, symbols, compact, inline }: {
  sources: readonly MarketNote[];
  symbols: readonly string[];
  compact?: boolean;
  inline?: boolean;
}) {
  return <>{useGuestSources(sources).map(({ id, Note }) => <Note key={id} symbols={symbols} compact={compact} inline={inline} />)}</>;
}
