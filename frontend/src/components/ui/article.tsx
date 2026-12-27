import { useId, type MouseEvent, type ReactNode } from "react";
import { cn } from "@/lib/utils";
import { focusStyle } from "@/components/ui/control";

export type ArticlePart = {
  /** The part's place in the article; also the id of its element, after the article's own. */
  id: string;
  title: string;
  /** How many things are in it, shown behind its name in the contents. */
  count?: number;
  /** Text as written, its line breaks kept, in lines of a readable length; or blocks of their own. */
  body: ReactNode;
};

/** A block of the page after the article, by its element's id. */
type Beyond = { id: string; title: string };

/** The nearest element around ``from`` that scrolls by itself; the page when there is none. */
function scrollerOf(from: HTMLElement) {
  for (let box = from.parentElement; box && box !== document.body; box = box.parentElement) {
    if (/auto|scroll/.test(getComputedStyle(box).overflowY) && box.scrollHeight > box.clientHeight + 1) return box;
  }
  return null;
}

/**
 * Brings a part under the contents, in the box that scrolls or with the page, whichever moves:
 * scrollIntoView would move both where a scrolling block is in a page that scrolls too.
 */
function goTo(event: MouseEvent<HTMLAnchorElement>, id: string) {
  const part = document.getElementById(id);
  // Another tab or window: the browser's own way.
  if (!part || event.metaKey || event.ctrlKey || event.shiftKey) return;
  event.preventDefault();
  const row = event.currentTarget.closest<HTMLElement>("[data-article-contents]")!;
  const box = scrollerOf(part);
  // The row covers what is under it. A block that has room for all of its text goes with the page:
  // its row does not stay then, and the page's own bars cover the part instead.
  const bars = parseFloat(getComputedStyle(part).scrollMarginTop) || 0;
  const stays = parseFloat(getComputedStyle(row).top) || 0;
  const stop = !box && !stays ? bars + 8 : row.offsetHeight + stays;
  const from = box ? box.getBoundingClientRect().top : 0;
  const top = part.getBoundingClientRect().top - from - stop;
  const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  (box ?? window).scrollBy({ top, behavior: still ? "auto" : "smooth" });
  part.focus({ preventScroll: true });
}

/** The parts by name in one row that stays in view, scrolling sideways when it is too short. */
function Contents({ parts, label, own, boxed, beyond }: {
  parts: readonly ArticlePart[]; label: string; own: string; boxed: boolean; beyond: readonly Beyond[];
}) {
  const links = [...parts.map((part) => ({ ...part, target: `${own}-${part.id}` })),
    ...beyond.map((block) => ({ ...block, count: undefined, target: block.id }))];
  return (
    <nav aria-label={label} data-article-contents
      className={cn("sticky z-[2] -mx-1 bg-(--list-ground,var(--card)) px-1 py-1.5",
        boxed ? "top-0" : "top-(--bar-height)")}>
      <ul className="no-scrollbar flex gap-1.5 overflow-x-auto">
        {links.map((part) => (
          <li key={part.id} className="shrink-0">
            <a href={`#${part.target}`} data-article-jump={part.id}
              onClick={(event) => goTo(event, part.target)}
              className={cn("inline-flex h-control items-center gap-1 rounded-control bg-muted px-control-x",
                "text-table whitespace-nowrap text-muted-foreground transition-colors duration-press",
                "hover:text-foreground", focusStyle, "focus-visible:-outline-offset-2")}>
              {part.title}
              {part.count != null && <span className="tabular-nums">{part.count}</span>}
            </a>
          </li>
        ))}
      </ul>
    </nav>
  );
}

/** A paragraph to read: at most 44 characters of Chinese a line, as many lines as written. */
const READING = "max-w-[44em] text-[15px] leading-[1.75] whitespace-pre-wrap [overflow-wrap:anywhere] "
  + "touch-input:text-[16px]";

/**
 * A long text to read: its title, a line about it, the points to know first in a box of their own,
 * the parts' names in a row that stays in view, then each part. ``boxed``: it scrolls inside a
 * block or a dialog (a Card with ``scroll``), not with the page. ``aside`` stands beside the text
 * where there is room for both, else after it.
 */
export function Article({ title, meta, lead, points, parts, contents, beyond = [], boxed = false, aside, className }: {
  title?: ReactNode;
  /** Under the title: marks, dates, the edition. */
  meta?: ReactNode;
  /** A gray line in the text's own words, as written. */
  lead?: ReactNode;
  points?: { title: string; lines: readonly string[] };
  parts: readonly ArticlePart[];
  /** Names the row of the parts; without it, or with fewer than two parts, there is no row. */
  contents?: string;
  /** Blocks further down the page, named after the parts: for a page that is one long column. */
  beyond?: readonly Beyond[];
  boxed?: boolean;
  aside?: ReactNode;
  className?: string;
}) {
  const own = useId();
  const text = (
    <div className="min-w-0">
      {title && <h3 data-article-title className="text-figure font-semibold [overflow-wrap:anywhere]">{title}</h3>}
      {meta && <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-caption text-muted-foreground">{meta}</div>}
      {lead && <p data-article-lead className="mt-1.5 text-table whitespace-pre-wrap text-muted-foreground">{lead}</p>}
      {points && points.lines.length > 0 && (
        <section data-article-points className="mt-3 rounded-control bg-muted px-3.5 py-2.5">
          <h4 className="text-block font-semibold">{points.title}</h4>
          {points.lines.map((line, index) => <p key={index} data-article-point className={READING}>{line}</p>)}
        </section>
      )}
      {contents && parts.length > 1 && <Contents parts={parts} label={contents} own={own} boxed={boxed} beyond={beyond} />}
      {parts.map((part) => (
        <section key={part.id} id={`${own}-${part.id}`} tabIndex={-1} data-article-part={part.id}
          aria-labelledby={`${own}-${part.id}-title`} className="mt-4 scroll-mt-(--bar-height) outline-none first:mt-0">
          <h4 id={`${own}-${part.id}-title`} className="mb-1 text-block font-semibold">{part.title}</h4>
          {typeof part.body === "string" ? <p className={READING}>{part.body}</p> : part.body}
        </section>
      ))}
    </div>
  );
  if (!aside) return <article data-article className={className}>{text}</article>;
  return (
    <article data-article className={cn("@container/article", className)}>
      <div className={"grid gap-x-10 gap-y-5 @min-[64rem]/article:grid-cols-[minmax(0,44rem)_minmax(0,1fr)]"}>
        {text}
        <div className="min-w-0">{aside}</div>
      </div>
    </article>
  );
}
