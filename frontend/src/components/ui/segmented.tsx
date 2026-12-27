import { useEffect, useRef, type KeyboardEvent, type ReactNode, type Ref } from "react";
import { ToggleGroup } from "radix-ui";
import { Link, type LinkProps } from "react-router-dom";
import { cn } from "@/lib/utils";
import { menuTarget } from "@/lib/menuKeys";
import { useFieldGroup } from "@/components/ui/field";

export type Segment<T extends string> = { value: T; label: ReactNode; title?: string; disabled?: boolean };
type Look = { label?: string; fill?: boolean; className?: string };

/** Keeps room for the bold words of a chosen part, so choosing another moves nothing. */
const boldRoom = cn("before:invisible before:block before:h-0 before:overflow-hidden before:font-semibold",
  "before:content-[attr(data-words)]");
const rowStyle = (fill: boolean) => cn(
  "no-scrollbar max-w-full min-w-0 overflow-x-auto rounded-control bg-muted p-0.5", fill ? "flex w-full" : "inline-flex");
const partStyle = (fill: boolean) => cn(
  "relative inline-grid h-[calc(var(--control-h)-4px)] min-w-control shrink-0 place-content-center px-control-x text-center",
  "rounded-[calc(var(--control-radius)-2px)] text-table whitespace-nowrap text-muted-foreground",
  "transition-colors duration-press ease-settle not-disabled:hover:text-foreground",
  "disabled:cursor-default disabled:opacity-50",
  "focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring",
  // Up to the edge of the row, so that a finger has the whole height of a control.
  "after:absolute after:-inset-y-0.5 after:inset-x-0",
  fill && "flex-auto px-1.5",
);
const chosenStyle = "bg-pick font-semibold text-foreground shadow-xs";

function Words({ children }: { children: ReactNode }) {
  return (
    <span data-words={typeof children === "string" ? children : undefined} className={boldRoom}>{children}</span>
  );
}

/** Scrolls the row to its chosen part, only as far as needed. */
function useChosenInView(value: string, count: number): Ref<HTMLDivElement> {
  const row = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const box = row.current;
    const chosen = box?.querySelector<HTMLElement>("[data-chosen]");
    if (!box || !chosen || box.scrollWidth <= box.clientWidth) return;
    // With a part of the next one showing, so that it is clear there is more.
    const spare = 24;
    const from = chosen.getBoundingClientRect().left - box.getBoundingClientRect().left + box.scrollLeft;
    const to = from + chosen.offsetWidth;
    if (from - spare < box.scrollLeft) box.scrollLeft = from - spare;
    else if (to + spare > box.scrollLeft + box.clientWidth) box.scrollLeft = to + spare - box.clientWidth;
  }, [value, count]);
  return row;
}

/**
 * A few choices side by side, one of them chosen. Each is as wide as its words; when they do not
 * fit, the row scrolls sideways and brings the chosen one into view. ``fill``: over the whole
 * width of its place, for the topics at the head of a panel. One stop of the Tab key; the arrow
 * keys, Home and End move between the choices, Enter or Space chooses. ``label`` names the group;
 * a Field around it does it too. Choices with an address of their own: SegmentedLinks.
 */
export function Segmented<T extends string>({ options, value, onValue, label, fill = false, disabled, className }:
  Look & { options: readonly Segment<T>[]; value: T; onValue: (value: T) => void; disabled?: boolean }) {
  const row = useChosenInView(value, options.length);
  const named = useFieldGroup();
  return (
    <ToggleGroup.Root ref={row} type="single" data-slot="segmented" role="radiogroup"
      {...(label ? { "aria-label": label } : named)} value={value} disabled={disabled}
      // The chosen one pressed again would leave nothing chosen.
      onValueChange={(next) => next && onValue(next as T)}
      className={cn(rowStyle(fill), className)}>
      {options.map((option) => (
        <ToggleGroup.Item key={option.value} value={option.value} title={option.title} disabled={option.disabled}
          data-value={option.value} data-chosen={option.value === value || undefined}
          className={cn(partStyle(fill), option.value === value && chosenStyle)}>
          <Words>{option.label}</Words>
        </ToggleGroup.Item>
      ))}
    </ToggleGroup.Root>
  );
}

export type SegmentLink<T extends string> = Omit<Segment<T>, "disabled">
  & Pick<LinkProps, "to" | "state" | "replace" | "preventScrollReset">;

/**
 * The same as links, for views that have an address of their own: they open in another tab, and
 * the current one is marked for a screen reader. The arrow keys, Home and End move between them.
 */
export function SegmentedLinks<T extends string>({ options, value, label, fill = false, className }:
  Look & { options: readonly SegmentLink<T>[]; value: T; label: string }) {
  const row = useChosenInView(value, options.length);
  const move = (event: KeyboardEvent<HTMLElement>) => {
    const links = [...event.currentTarget.querySelectorAll<HTMLElement>("a")];
    const target = menuTarget(event.key, links.indexOf(document.activeElement as HTMLElement), links.length);
    if (target === null) return;
    event.preventDefault();
    links[target].focus();
  };
  return (
    <nav aria-label={label} onKeyDown={move} className={cn("flex max-w-full min-w-0", fill && "w-full", className)}>
      <div ref={row} data-slot="segmented" className={rowStyle(fill)}>
        {options.map(({ value: own, label: words, ...link }) => (
          <Link key={own} {...link} data-value={own} aria-current={own === value ? "page" : undefined}
            data-chosen={own === value || undefined} className={cn(partStyle(fill), own === value && chosenStyle)}>
            <Words>{words}</Words>
          </Link>
        ))}
      </div>
    </nav>
  );
}
