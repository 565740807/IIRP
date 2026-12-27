import { useRef, type MouseEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { SlidersHorizontal, X } from "lucide-react";
import { formatNumber } from "@/lib/format";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Chip } from "@/components/ui/chip";
import type { FilterChip } from "@/components/ui/filter-bar";
import { IconButton } from "@/components/ui/icon-button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";

function MoreButton({ changed, children }: { changed: number; children: ReactNode }) {
  const { t } = useTranslation();
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Chip data-more-filters label={t("ui.filter.more")} count={changed || undefined}
          changed={changed > 0}>
          <SlidersHorizontal className="size-3.5 shrink-0" aria-hidden />
        </Chip>
      </PopoverTrigger>
      <PopoverContent align="start"
        className={"max-h-(--radix-popover-content-available-height) w-80 max-w-[calc(100vw-1rem)] "
          + "space-y-3 overflow-y-auto rounded-control text-body"}>
        {children}
      </PopoverContent>
    </Popover>
  );
}

/** "38 rows", or "38 of 1,204" while filters hide some. */
function Count({ count, total }: { count: number; total?: number }) {
  const { t } = useTranslation();
  const shown = formatNumber(count, 0);
  const part = total !== undefined && total !== count;
  return (
    <span role="status" data-filter-count={count}
      className="text-caption text-muted-foreground tabular-nums">
      {part ? t("ui.filter.count_of", { shown, total: formatNumber(total, 0) })
        : t("ui.filter.count", { count, shown })}
    </span>
  );
}

/**
 * The filters above a list or a result in one row that wraps: a main action or summary, search,
 * the main switch, the filters with their values, "More filters", how many rows are left and the
 * way back to no filter; the column settings and the time of the data sit at the right end.
 */
export function FilterRow({
  label, lead, search, primary, facets, more, moreChanged = 0, count, total, onReset, applied = [],
  end, className,
}: {
  /** What the row filters, for a screen reader. */
  label: string;
  lead?: ReactNode;
  search?: ReactNode;
  /** The main switch, a Segmented of at most four parts. */
  primary?: ReactNode;
  /** Buttons that show their filter's value (Chip). */
  facets?: ReactNode;
  /** The filters behind "More filters", and how many of them differ from their defaults. */
  more?: ReactNode;
  moreChanged?: number;
  /** The rows left, and all of them; without a count while they are being read. */
  count?: number;
  total?: number;
  /** Back to the defaults; given only while a filter differs from its default. */
  onReset?: () => void;
  /** Conditions no button shows, such as those behind "More filters", each with its own remove. */
  applied?: readonly FilterChip[];
  end?: ReactNode;
  className?: string;
}) {
  const { t } = useTranslation();
  const row = useRef<HTMLDivElement>(null);
  // These buttons go away with the filter they undo: a reader at the keyboard goes on from the row.
  const undo = (event: MouseEvent, act: () => void) => {
    if (event.detail === 0) row.current?.querySelector<HTMLElement>("button:not(:disabled), input, select, a")?.focus();
    act();
  };
  return (
    <div data-filter-bar className={cn("min-w-0 space-y-2", className)}>
      <div ref={row} role="group" aria-label={label} className="flex min-w-0 flex-wrap items-center gap-2.5">
        {lead}
        {search}
        {primary}
        {facets}
        {more && <MoreButton changed={moreChanged}>{more}</MoreButton>}
        {count !== undefined && <Count count={count} total={total} />}
        {onReset && (
          <Button variant="link" size="control" data-filter-reset onClick={(event) => undo(event, onReset)}
            className="px-1 font-medium">{t("ui.filter.clear")}</Button>
        )}
        {end && (
          <div className={"ml-auto flex min-w-0 flex-wrap items-center gap-2.5 text-caption "
            + "text-muted-foreground"}>{end}</div>
        )}
      </div>
      {applied.length > 0 && (
        <div data-filter-chips className="flex min-w-0 flex-wrap items-center gap-2">
          {applied.map((chip) => (
            <span key={chip.id} data-filter-chip={chip.id} className={"inline-flex h-control max-w-full "
              + "items-center rounded-control bg-muted pl-control-x text-table"}>
              <span className="truncate" title={chip.label}>{chip.label}</span>
              <IconButton label={t("ui.filter.remove", { name: chip.label })}
                onClick={(event) => undo(event, chip.onRemove)}>
                <X className="size-3.5" />
              </IconButton>
            </span>
          ))}
        </div>
      )}
    </div>
  );
}
