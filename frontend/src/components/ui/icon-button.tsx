import type { ComponentProps, ReactNode } from "react";
import { Slot } from "radix-ui";
import { cn } from "@/lib/utils";
import { focusStyle } from "@/components/ui/control";

/**
 * A button that is only an icon: ``label`` says what it does, to a screen reader and on hover.
 * ``mark`` puts a dot on it (something new behind it); say what is new in the label as well.
 * ``count`` puts a number there instead and reads it after the label; none or 0 shows nothing.
 * ``asChild``: the child, a link, is drawn as the button.
 */
export function IconButton({ label, mark = false, count, pressed, asChild = false, className, children, ...props }:
  Omit<ComponentProps<"button">, "aria-label"> & {
    label: string; mark?: boolean; count?: number; pressed?: boolean; asChild?: boolean; children: ReactNode;
  }) {
  const name = count ? `${label} (${count})` : label;
  const Comp = asChild ? Slot.Root : "button";
  return (
    <Comp data-slot="icon-button" {...(!asChild && { type: "button" })} title={name} aria-label={name}
      aria-pressed={pressed} data-mark={(mark && !count) || undefined} data-count={count || undefined} {...props}
      className={cn(
        "relative inline-grid size-control shrink-0 place-items-center rounded-control text-muted-foreground",
        "transition-colors duration-press ease-settle not-disabled:hover:bg-muted not-disabled:hover:text-foreground",
        "aria-expanded:bg-muted aria-expanded:text-foreground aria-pressed:bg-muted aria-pressed:text-foreground",
        "disabled:cursor-default disabled:opacity-40 [&_svg]:pointer-events-none [&_svg:not([class*='size-'])]:size-4.5",
        // Placed from the middle, so it stays at the icon's corner whatever the button's size.
        "data-mark:after:absolute data-mark:after:top-[calc(50%-12px)] data-mark:after:left-[calc(50%+4px)]",
        "data-mark:after:size-2",
        "data-mark:after:rounded-full data-mark:after:bg-foreground",
        // The number is drawn by the style, so a link's own child stays its only child.
        "data-count:after:absolute data-count:after:bottom-[calc(50%+3px)] data-count:after:left-[calc(50%+2px)]",
        "data-count:after:min-w-4 data-count:after:rounded-full data-count:after:bg-primary data-count:after:px-1",
        "data-count:after:text-center data-count:after:text-xs data-count:after:leading-4 data-count:after:font-semibold",
        "data-count:after:text-primary-foreground data-count:after:content-[attr(data-count)]", focusStyle, className)}>
      {children}
    </Comp>
  );
}
