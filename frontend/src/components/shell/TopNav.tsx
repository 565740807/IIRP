import { useLayoutEffect, useRef, type KeyboardEvent } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useSections } from "@/lib/currentSection";
import { menuTarget } from "@/lib/menuKeys";
import { cn } from "@/lib/utils";

/** Left and right arrows, Home and End move between the entries; Tab keeps its order. */
function moveFocus(event: KeyboardEvent<HTMLElement>) {
  const items = [...event.currentTarget.querySelectorAll<HTMLElement>("[data-nav-item]")];
  const next = menuTarget(event.key, items.indexOf(event.target as HTMLElement), items.length);
  if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key) || next === null) return;
  event.preventDefault();
  items[next].focus();
}

/**
 * The sections of the application in the top bar (lib/sections), each leading to its first page.
 * Where they do not fit they scroll sideways, the current one in view. For fingers they are one
 * rounded group in the middle of the bar.
 */
export function TopNav() {
  const { t } = useTranslation();
  const { entries, current } = useSections();
  const row = useRef<HTMLElement>(null);
  const active = current?.section.key;
  useLayoutEffect(() => {
    const box = row.current;
    if (!box) return;
    const reveal = () => {
      const link = box.querySelector<HTMLElement>('[aria-current="page"]');
      if (!link || box.scrollWidth <= box.clientWidth) return;
      const spare = 24;
      const from = link.getBoundingClientRect().left - box.getBoundingClientRect().left + box.scrollLeft;
      if (from - spare < box.scrollLeft) box.scrollLeft = from - spare;
      else if (from + link.offsetWidth + spare > box.scrollLeft + box.clientWidth) {
        box.scrollLeft = from + link.offsetWidth + spare - box.clientWidth;
      }
    };
    reveal();
    // The entries widen once the page's font has loaded; the room changes with the window.
    const resized = new ResizeObserver(reveal);
    for (const element of [box, ...box.children]) resized.observe(element);
    return () => resized.disconnect();
  }, [active]);
  return (
    <nav ref={row} aria-label={t("ui.nav.label")} onKeyDown={moveFocus}
      className={cn("no-scrollbar scroll-fade-x flex min-w-0 items-center gap-0.5 overflow-x-auto [--scroll-fade-size:2rem]",
        "touch-input:mx-auto touch-input:rounded-full touch-input:bg-muted touch-input:p-[3px]")}>
      {entries.map((entry) => (
        <Link key={entry.key} to={entry.to} data-nav-item={entry.key}
          aria-current={entry.key === active ? "page" : undefined}
          className={cn("flex h-control shrink-0 items-center rounded-control px-3 text-body whitespace-nowrap",
            "outline-none transition-colors duration-press focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset",
            "touch-input:rounded-full touch-input:px-4",
            entry.key === active ? "bg-muted font-semibold text-foreground touch-input:bg-pick touch-input:shadow-xs"
              : "text-muted-foreground hover:text-foreground")}>
          {t(entry.label)}
        </Link>
      ))}
    </nav>
  );
}
