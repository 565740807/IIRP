import { useLayoutEffect, useRef, type ReactNode } from "react";
import { Link, type To } from "react-router-dom";
import { cn } from "@/lib/utils";
import { revealInRow } from "@/lib/revealInRow";
import { Frame, Slot } from "@/components/layout/frame";

export type SettingsItem = {
  key: string; label: ReactNode; to: To; state?: unknown;
  /** After the name: how many, or what is wrong. */
  mark?: ReactNode;
};
export type SettingsGroup = { label?: ReactNode; items: readonly SettingsItem[] };

/**
 * Settings by subject: the subjects in groups at the left, where they stay, and one of them at
 * the right, no wider than reads well (``wide``: over all the room, for one that is mostly tables).
 * With less room the subjects are one row under the head.
 */
export function SettingsLayout({ head, notice, label, groups, current, wide = false, children }: {
  head?: ReactNode;
  notice?: ReactNode;
  /** What the list of subjects is called, for a screen reader. */
  label: string;
  groups: readonly SettingsGroup[];
  current?: string;
  wide?: boolean;
  children: ReactNode;
}) {
  const row = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    if (row.current) return revealInRow(row.current);
  }, [current]);
  return (
    // The row of subjects is as high as a control and its own padding, and stays in view too.
    <Frame layout="settings" className={cn("[--bar-height:calc(var(--topbar-h)+var(--control-h)+1rem)]",
      "page-wide:[--bar-height:var(--topbar-h)]")}>
      <Slot name="head">{head}</Slot>
      <Slot name="notice">{notice}</Slot>
      <div className="flex min-w-0 flex-col gap-blocks page-wide:flex-row">
        <nav ref={row} aria-label={label} data-slot="subjects" className={cn(
          "no-scrollbar sticky top-(--topbar-h) z-20 flex min-w-0 gap-1 overflow-x-auto bg-background py-2",
          "page-wide:top-[calc(var(--topbar-h)+var(--page-py))] page-wide:block page-wide:w-[230px]",
          "page-wide:max-h-[calc(var(--page-h)-var(--page-py)-var(--page-pb))] page-wide:shrink-0 page-wide:self-start",
          "page-wide:overflow-y-auto page-wide:py-0")}>
          {groups.map((group, index) => (
            <div key={index} className="contents page-wide:block">
              {group.label && (
                <p className="hidden px-2.5 pt-3 pb-1 text-caption text-muted-foreground page-wide:block">
                  {group.label}
                </p>
              )}
              {group.items.map((item) => (
                <Link key={item.key} to={item.to} state={item.state} data-subject={item.key}
                  aria-current={item.key === current ? "page" : undefined}
                  className={cn("flex min-h-control min-w-control shrink-0 items-center justify-between gap-2",
                    "rounded-control px-2.5 text-body whitespace-nowrap outline-none",
                    "transition-colors duration-press hover:bg-muted page-wide:whitespace-normal",
                    "focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset",
                    item.key === current && "bg-muted font-semibold")}>
                  <span className="min-w-0">{item.label}</span>
                  {item.mark && <span className="text-caption text-muted-foreground">{item.mark}</span>}
                </Link>
              ))}
            </div>
          ))}
        </nav>
        <Slot name="subject" className={cn("flex flex-1 flex-col gap-blocks", !wide && "max-w-[900px]")}>{children}</Slot>
      </div>
    </Frame>
  );
}
