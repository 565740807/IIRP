import type { ComponentProps } from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const tagVariants = cva(
  "inline-flex max-w-full min-w-0 items-center gap-1 rounded-sm px-1.5 align-middle "
    + "text-caption leading-5 whitespace-nowrap [&>svg]:size-3 [&>svg]:shrink-0",
  {
    variants: {
      tone: {
        // A kind or a source: the usual one.
        neutral: "bg-muted text-muted-foreground",
        // What stands out among its neighbours ("new", "next").
        strong: "bg-primary font-semibold text-primary-foreground",
        // A rise or a purchase, a fall or a sale. The words say which; color alone never does.
        up: "bg-up-soft text-up",
        down: "bg-down-soft text-down",
        // Delayed or partial data, and what the AI marked uncertain.
        warn: "bg-warn-soft text-warn",
        doubt: "bg-doubt-soft text-doubt",
      },
    },
    defaultVariants: { tone: "neutral" },
  },
);

/**
 * A small label beside a name or a figure: a kind, a source, a state. It is text, not a
 * control: something to press is a ``Chip`` or a button. Words that do not fit are cut off with
 * an ellipsis and shown in full on hover or a tap.
 */
export function Tag({ tone, className, children, ...props }:
  ComponentProps<"span"> & VariantProps<typeof tagVariants>) {
  return (
    <span data-slot="tag" className={cn(tagVariants({ tone }), className)} {...props}>
      {typeof children === "string"
        ? <span className="truncate" title={children}>{children}</span> : children}
    </span>
  );
}
