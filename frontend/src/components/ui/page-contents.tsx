import { useEffect, useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { activeSection } from "@/lib/sectionNav";
import { cn } from "@/lib/utils";

export type ContentsItem = { id: string; label: string };

// Below the top bar and this one: where a section counts as "being read". In a page's own bar
// (StudyLayout) that is as high as what is in it, and sections stop a little below it.
const readingLine = (own: Element | null) => {
  const bar = own?.closest("[data-slot=bar]");
  return bar ? bar.getBoundingClientRect().bottom + 32
    : (document.querySelector("[data-scroll-header]")?.getBoundingClientRect().bottom ?? 0) + 64;
};

/**
 * Contents of a long page, sticky under the header: one link per section and
 * the section being read highlighted. Sections are elements with these ids;
 * missing ones (not rendered or not shown yet) are skipped. ``actions`` sit at its right
 * end, for page-wide choices that stay in reach while reading.
 *
 * Links that do not fit scroll sideways: the cut end fades out to show there is
 * more, the mouse wheel scrolls the row while over it, and the highlighted link
 * is scrolled into view as the reader moves through the page.
 */
export function PageContents({ items, actions, className }: {
  items: ContentsItem[];
  actions?: ReactNode;
  className?: string;
}) {
  const { t } = useTranslation();
  const present = items.filter((item) => typeof document === "undefined" || document.getElementById(item.id));
  const [active, setActive] = useState<string | null>(items[0]?.id ?? null);
  const signature = items.map((item) => item.id).join(",");
  const strip = useRef<HTMLDivElement>(null);
  const gone = useRef<string | null>(null);
  useEffect(() => {
    const row = strip.current;
    if (!row) return;
    // A vertical wheel turn scrolls the row sideways until its end, then the page.
    const wheel = (event: WheelEvent) => {
      if (Math.abs(event.deltaX) > Math.abs(event.deltaY) || row.scrollWidth <= row.clientWidth) return;
      const room = event.deltaY > 0 ? row.scrollWidth - row.clientWidth - row.scrollLeft : row.scrollLeft;
      if (room < 1) return;
      event.preventDefault();
      row.scrollLeft += event.deltaY;
    };
    row.addEventListener("wheel", wheel, { passive: false });
    return () => row.removeEventListener("wheel", wheel);
  }, []);
  useEffect(() => {
    const row = strip.current;
    const link = active && row?.querySelector<HTMLElement>(`[data-contents-id="${CSS.escape(active)}"]`);
    if (!row || !link) return;
    // Only the row scrolls; scrollIntoView would also move the page.
    const left = link.offsetLeft - row.offsetLeft;
    const pad = 32;
    if (left < row.scrollLeft + pad) row.scrollTo({ left: Math.max(0, left - pad) });
    else if (left + link.offsetWidth > row.scrollLeft + row.clientWidth - pad) {
      row.scrollTo({ left: left + link.offsetWidth - row.clientWidth + pad });
    }
  }, [active]);
  useEffect(() => {
    let frame = 0;
    const update = () => {
      frame = 0;
      const tops = signature.split(",").flatMap((id) => {
        const element = document.getElementById(id);
        return element?.getClientRects().length ? [{ id, top: element.getBoundingClientRect().top }] : [];
      });
      const end = window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 4;
      const read = window.scrollY < 1 ? tops[0]?.id
        : activeSection(tops, readingLine(strip.current), end);
      // Blocks side by side are read together: the one gone to is marked, else the first.
      const top = tops.find((section) => section.id === read)?.top ?? 0;
      const beside = tops.filter((section) => Math.abs(section.top - top) < 2).map((section) => section.id);
      setActive(beside.find((id) => id === gone.current) ?? beside[0] ?? read ?? null);
    };
    const schedule = () => { if (!frame) frame = window.requestAnimationFrame(update); };
    update();
    window.addEventListener("scroll", schedule, { passive: true });
    window.addEventListener("resize", schedule);
    const observer = new ResizeObserver(schedule);
    observer.observe(document.body);
    return () => {
      window.removeEventListener("scroll", schedule);
      window.removeEventListener("resize", schedule);
      observer.disconnect();
      if (frame) window.cancelAnimationFrame(frame);
    };
  }, [signature]);
  if (present.length < 2 && items.length < 2) return null;
  const go = (id: string) => {
    const element = document.getElementById(id);
    if (!element) return;
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    element.scrollIntoView({ block: "start", behavior: reduced ? "auto" : "smooth" });
    gone.current = id;
    setActive(id);
  };
  return (
    <nav
      aria-label={t("ui.view.contents")}
      data-page-contents
      className={cn("sticky top-topbar z-20 -mx-1 flex flex-wrap items-center gap-1 border-b bg-background/95 px-1 py-1.5 backdrop-blur", className)}
    >
      <span className="mr-1 shrink-0 text-xs text-muted-foreground">{t("ui.view.contents")}</span>
      <div ref={strip} data-contents-strip
        className="no-scrollbar scroll-fade-x flex min-w-0 flex-[1_1_10rem] items-center gap-1 overflow-x-auto [--scroll-fade-size:3rem]">
        {items.map((item) => (
          <button
            key={item.id}
            type="button"
            data-contents-id={item.id}
            onClick={() => go(item.id)}
            aria-current={active === item.id ? "location" : undefined}
            className={cn(
              "h-control shrink-0 rounded-control px-2.5 text-caption whitespace-nowrap text-muted-foreground transition-colors hover:bg-accent hover:text-foreground",
              active === item.id && "bg-accent font-medium text-foreground",
            )}
          >
            {item.label}
          </button>
        ))}
      </div>
      {actions && <div className="ml-auto flex max-w-full min-w-0 flex-wrap items-center justify-end gap-x-3 gap-y-1 pl-2">{actions}</div>}
    </nav>
  );
}
