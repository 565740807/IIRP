import type { ComponentProps, ReactNode } from "react";
import { ChevronDown } from "lucide-react";
import { cn } from "@/lib/utils";
import { focusStyle } from "@/components/ui/control";

/**
 * A filter as a button that says what it is set to. With ``menu`` it opens the choices (put it in
 * a PopoverTrigger asChild); with ``pressed`` it is itself on or off. ``changed``: the value
 * differs from the default. ``count`` shows how many match.
 */
export function Chip({ label, value, count, menu = false, pressed, changed = false, className, children, ...props }:
  Omit<ComponentProps<"button">, "value"> & {
    label: ReactNode;
    value?: ReactNode;
    count?: ReactNode;
    menu?: boolean;
    pressed?: boolean;
    changed?: boolean;
  }) {
  return (
    <button type="button" data-slot="chip" aria-pressed={pressed} data-changed={changed || undefined} {...props}
      className={cn(
        "inline-flex h-control max-w-full min-w-control shrink-0 items-center justify-center gap-1.5 rounded-control",
        "bg-muted px-control-x text-table whitespace-nowrap transition-colors duration-press ease-settle",
        "not-disabled:hover:bg-accent disabled:cursor-default disabled:opacity-50",
        "aria-expanded:bg-accent data-changed:ring-1 data-changed:ring-foreground data-changed:ring-inset",
        "aria-pressed:bg-primary aria-pressed:text-primary-foreground aria-pressed:not-disabled:hover:bg-primary",
        focusStyle, className)}>
      {children}
      <span className={cn("truncate", value !== undefined && "shrink-0 text-muted-foreground")}>{label}</span>
      {value !== undefined && (
        <span className="truncate font-medium" title={typeof value === "string" ? value : undefined}>{value}</span>
      )}
      {count !== undefined && (
        <span className={cn("tabular-nums", !pressed && "text-muted-foreground")}>{count}</span>
      )}
      {menu && <ChevronDown aria-hidden className="-mr-0.5 size-3.5 shrink-0 text-muted-foreground" />}
    </button>
  );
}
