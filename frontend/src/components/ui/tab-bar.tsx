import { useRef, type KeyboardEvent, type ReactNode } from "react";
import { cn } from "@/lib/utils";

export type TabItem<T extends string> = { id: T; label: ReactNode; count?: number | null };

// The keys that move between tabs: the previous and next one (wrapping), the first and the last.
const MOVES: Record<string, (index: number, count: number) => number> = {
  ArrowLeft: (index, count) => (index - 1 + count) % count,
  ArrowRight: (index, count) => (index + 1) % count,
  Home: () => 0,
  End: (_, count) => count - 1,
};

/**
 * One row of tabs, each with an optional count; one table or view shows at a time. ``panels``:
 * the id prefix of the panels the tabs show (each panel's id is the prefix and the tab's id):
 * then the tabs name their panels, only the chosen tab is in the page's tab order and the arrow
 * keys, Home and End choose another. ``dense``: shorter tabs, for the head of a small block.
 */
export function TabBar<T extends string>({ items, value, onChange, label, className, panels, dense = false }: {
  items: TabItem<T>[];
  value: T;
  onChange: (value: T) => void;
  label: string;
  className?: string;
  panels?: string;
  dense?: boolean;
}) {
  const row = useRef<HTMLDivElement>(null);
  const move = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    const next = MOVES[event.key];
    if (!panels || !next) return;
    event.preventDefault();
    const target = next(index, items.length);
    onChange(items[target].id);
    row.current?.querySelectorAll<HTMLButtonElement>("[role=tab]")[target]?.focus();
  };
  return (
    <div ref={row} role="tablist" aria-label={label} className={cn("flex flex-wrap gap-x-0.5 border-b", className)}>
      {items.map((item, index) => {
        const active = item.id === value;
        return (
          <button
            key={item.id}
            type="button"
            role="tab"
            aria-selected={active}
            id={panels && `${panels}${item.id}-tab`}
            aria-controls={panels && `${panels}${item.id}`}
            tabIndex={panels && !active ? -1 : undefined}
            data-tab={item.id}
            onClick={() => onChange(item.id)}
            onKeyDown={(event) => move(event, index)}
            className={cn(
              "-mb-px inline-flex shrink-0 items-center gap-1.5 border-b-2 border-transparent px-2.5 py-2 text-sm whitespace-nowrap text-muted-foreground transition-colors hover:text-foreground",
              dense && "gap-1 px-2 py-1.5",
              active && "border-primary font-medium text-foreground",
            )}
          >
            {item.label}
            {item.count != null && (
              <span className={cn("rounded-full bg-secondary px-1.5 text-xs tabular-nums", active && "bg-primary text-primary-foreground")}>{item.count}</span>
            )}
          </button>
        );
      })}
    </div>
  );
}
