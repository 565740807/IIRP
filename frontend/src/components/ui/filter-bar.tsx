import { useState, type KeyboardEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Check, ChevronDown, SlidersHorizontal, X } from "lucide-react";
import { cn } from "@/lib/utils";
import { menuTarget } from "@/lib/menuKeys";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";

/** One filter that differs from its default, shown under the bar with its own remove button. */
export type FilterChip = { id: string; label: string; onRemove: () => void };

const triggerStyle = cn(
  "inline-flex h-7 shrink-0 items-center gap-1 rounded-md border bg-card px-2.5 text-xs",
  "whitespace-nowrap hover:bg-accent disabled:pointer-events-none disabled:opacity-60",
);
const chipStyle = cn(
  "inline-flex h-6 items-center gap-0.5 rounded-full border bg-secondary/60",
  "pr-0.5 pl-2 text-xs",
);
const optionStyle = cn(
  "flex w-full items-center gap-2 rounded px-2 py-1.5",
  "text-left text-xs hover:bg-accent",
);
const chipRemoveStyle = cn(
  "grid size-5 place-items-center rounded-full text-muted-foreground",
  "hover:bg-accent hover:text-foreground",
);
const linkStyle = cn(
  "text-xs text-muted-foreground underline-offset-2",
  "hover:text-foreground hover:underline",
);

/**
 * A page's filters in one row: an optional lead (title, time), search, the main
 * segment (at most four choices), facet buttons and "More"; status and column
 * buttons sit at the right end. Filters that differ from their defaults repeat
 * under the row as removable chips with a "Reset" for all of them.
 */
export function FilterBar({
  label, lead, search, primary, facets, more, end, chips = [], onReset, className,
}: {
  label: string;
  lead?: ReactNode;
  search?: ReactNode;
  primary?: ReactNode;
  facets?: ReactNode;
  more?: ReactNode;
  end?: ReactNode;
  chips?: readonly FilterChip[];
  onReset?: () => void;
  className?: string;
}) {
  const { t } = useTranslation();
  return (
    <div className={cn("space-y-1.5", className)} data-filter-bar>
      <div role="group" aria-label={label} className="flex flex-wrap items-center gap-x-2 gap-y-2">
        {lead}
        {search}
        {primary}
        {facets}
        {more}
        {end && (
          <div className="ml-auto flex items-center gap-2 text-xs text-muted-foreground">{end}</div>
        )}
      </div>
      {chips.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5" data-filter-chips>
          {chips.map((chip) => (
            <span key={chip.id} data-filter-chip={chip.id} className={chipStyle}>
              {chip.label}
              <button type="button" onClick={chip.onRemove} className={chipRemoveStyle}
                aria-label={t("ui.filter.remove", { name: chip.label })}>
                <X className="size-3" />
              </button>
            </span>
          ))}
          {onReset && (
            <button type="button" onClick={onReset} data-filter-reset
              className={cn("px-1", linkStyle)}>
              {t("ui.filter.reset")}
            </button>
          )}
        </div>
      )}
    </div>
  );
}

export type FacetOption = { value: string; label: string; title?: string };

/**
 * A single-choice facet: a button naming the filter and its value; the choices
 * open under it as a menu (arrow keys move, Enter chooses). ``note`` adds a line
 * of explanation under the choices.
 */
export function FacetSelect({ label, value, options, onChange, changed, note, facet, disabled }: {
  label: string;
  value: string;
  options: readonly FacetOption[];
  onChange: (value: string) => void;
  changed?: boolean;
  note?: ReactNode;
  facet?: string;
  /** Not to be opened yet, e.g. while the value it starts from is still loading. */
  disabled?: boolean;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const shown = options.find((option) => option.value === value)?.label ?? value;
  // The chosen option takes the focus on opening; the others are reached by arrow keys.
  const focused = Math.max(0, options.findIndex((option) => option.value === value));
  const move = (event: KeyboardEvent<HTMLDivElement>) => {
    const items = [...event.currentTarget.querySelectorAll<HTMLElement>("[role=menuitemradio]")];
    const current = items.indexOf(document.activeElement as HTMLElement);
    const target = menuTarget(event.key, current, items.length);
    if (target === null) return;
    event.preventDefault();
    items[target].focus();
  };
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button type="button" data-facet={facet} disabled={disabled}
          className={cn(triggerStyle, changed && "border-primary")}
          aria-label={t("ui.filter.chip", { name: label, value: shown })}>
          <span className="text-muted-foreground">{label}</span>
          <span className="font-medium">{shown}</span>
          <ChevronDown className="size-3 text-muted-foreground" />
        </button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-auto min-w-40 p-1">
        <div role="menu" aria-label={label} onKeyDown={move} className="max-h-80 overflow-y-auto">
          {options.map((option, position) => (
            <button key={option.value} type="button" role="menuitemradio" title={option.title}
              aria-checked={option.value === value} tabIndex={position === focused ? 0 : -1}
              onClick={() => { onChange(option.value); setOpen(false); }}
              className={optionStyle}>
              <Check className={cn("size-3.5 shrink-0", option.value !== value && "invisible")} />
              {option.label}
            </button>
          ))}
        </div>
        {note && (
          <div className="mt-1 max-w-72 border-t px-2 pt-1.5 pb-1 text-xs text-muted-foreground">
            {note}
          </div>
        )}
      </PopoverContent>
    </Popover>
  );
}

/** "More filters": the secondary filters in a panel; the badge counts those changed. */
export function MoreFilters({ changed, children }: { changed: number; children: ReactNode }) {
  const { t } = useTranslation();
  return (
    <Popover>
      <PopoverTrigger asChild>
        <button type="button" data-more-filters className={triggerStyle}>
          <SlidersHorizontal className="size-3.5" />
          {t("ui.filter.more")}
          {changed > 0 && (
            <span className="rounded-full bg-primary px-1.5 text-primary-foreground tabular-nums">
              {changed}
            </span>
          )}
        </button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-80 space-y-3">{children}</PopoverContent>
    </Popover>
  );
}
