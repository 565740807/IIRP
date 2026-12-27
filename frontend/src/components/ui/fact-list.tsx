import type { ReactNode } from "react";
import { InfoTip } from "@/components/ui/info";
import { cn } from "@/lib/utils";

export type Fact = {
  key: string;
  label: ReactNode;
  /** Already formatted; a missing one (null) prints as a dash. */
  value: ReactNode;
  /** The explanation behind an ⓘ beside the name. */
  info?: ReactNode;
};

/**
 * Names with their values, one pair per line with a rule between: what a company, a trade or a
 * setting is made of. Long names and values wrap, so nothing is cut off. Figures to compare
 * across rows belong in a ``Table``.
 */
export function FactList({ facts, className }: {
  facts: readonly Fact[];
  className?: string;
}) {
  return (
    <dl data-slot="fact-list"
      className={cn("min-w-0 divide-y text-table", className)}>
      {facts.map((fact) => (
        <div key={fact.key} className="flex items-baseline justify-between gap-4 py-1.5">
          <dt className="max-w-1/2 min-w-0 shrink-0 break-words text-muted-foreground">
            {fact.label}{fact.info && <>{" "}<InfoTip>{fact.info}</InfoTip></>}
          </dt>
          <dd className="min-w-0 text-right [overflow-wrap:anywhere] tabular-nums">
            {fact.value ?? "—"}
          </dd>
        </div>
      ))}
    </dl>
  );
}
