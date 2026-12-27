import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { CalendarDays, Circle, Newspaper, UserRound, Zap } from "lucide-react";
import { tm } from "@/i18n";
import type { BoardItem } from "@/lib/watchlist";
import { markHref, markIcon, type Mark } from "@/lib/watchlistSignals";
import { cn } from "@/lib/utils";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

export type RowMarks = { shown: readonly Mark[]; all: readonly Mark[] };

// Every kind has its own shape in one neutral color; none is told apart by color alone.
// The kinds an optional feature registers bring theirs.
const ICONS: Readonly<Record<string, ReactNode>> = {
  move: <Zap className="size-3 fill-current" aria-hidden />,
  earnings: <CalendarDays className="size-3" aria-hidden />,
  news: <Newspaper className="size-3" aria-hidden />,
  person: <UserRound className="size-3" aria-hidden />,
  insider: (
    <span aria-hidden className={cn("flex size-3 items-center justify-center rounded-[3px]",
      "border border-current text-[8px] leading-none font-bold")}>I</span>
  ),
  current: <Circle className="size-2.5" aria-hidden />,
};
const iconOf = (mark: Mark) => ICONS[mark.kind] ?? markIcon(mark.kind);

// The room one icon takes: three fit after a five-letter code beside a four-digit price.
const SLOT = "flex size-3 shrink-0 items-center justify-center";

/** Every mark of the row, one line each: the hover of each of its icons. */
export function MarkLines({ marks }: { marks: readonly Mark[] }) {
  return (
    <ul className="space-y-1" data-watch-mark-lines>
      {marks.map((mark, index) => (
        <li key={index} className="flex items-start gap-1.5">
          <span className={cn(SLOT, "mt-0.5")}>{iconOf(mark)}</span>
          <span className="whitespace-pre-line">{tm(mark.text)}</span>
        </li>
      ))}
    </ul>
  );
}

/**
 * An icon opens the company page at its block (or the feature's own page); its name is its
 * own line of the hover.
 */
function MarkLink({ item, mark, all }: { item: BoardItem; mark: Mark; all: readonly Mark[] }) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Link to={mark.href ?? markHref(item, mark.anchor)} aria-label={tm(mark.text)}
          data-watch-mark={mark.kind}
          className={cn(SLOT, mark.icon && "w-auto",
            "pointer-events-auto rounded-sm text-foreground/70 outline-none",
            "hover:bg-accent hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring")}>
          {mark.icon ?? iconOf(mark)}
        </Link>
      </TooltipTrigger>
      <TooltipContent side="right" className="block max-w-72">
        <MarkLines marks={all} />
      </TooltipContent>
    </Tooltip>
  );
}

/**
 * A row's code line: the code (or "name not known locally"), the stopped note and the
 * mark icons. The row's link holds the text with empty room for the icons ("text"); a
 * layer over the row holds the icon links after an invisible copy of the text ("icons"),
 * so the icons sit right after the code yet are not inside the row's link.
 */
export function CodeLine({ item, named, marks, part }: {
  item: BoardItem;
  named: boolean;
  marks: RowMarks;
  part: "text" | "icons";
}) {
  const { t } = useTranslation();
  const text = named ? item.ticker : t("ui.watchlist.rail.no_name");
  const copy = part === "icons";
  return (
    <span className="flex min-w-0 items-center gap-1 text-caption leading-4 text-muted-foreground">
      <span className={cn("min-w-0 truncate", copy && "invisible")} aria-hidden={copy || undefined}
        title={copy ? undefined : text} data-watch-code={copy ? undefined : ""}>{text}</span>
      {item.quiet && (
        <span data-watch-quiet={copy ? undefined : ""} aria-hidden={copy || undefined}
          className={cn("shrink-0 rounded bg-warn-soft px-1 font-medium text-warn",
            copy && "invisible")}>
          {t("ui.watchlist.rail.quiet")}
        </span>
      )}
      {marks.shown.length > 0 && (
        <span className="flex shrink-0 gap-px">
          {marks.shown.map((mark, index) => copy
            ? <MarkLink key={index} item={item} mark={mark} all={marks.all} />
            : <span key={index} aria-hidden className={cn(SLOT, mark.icon && "invisible w-auto")}>
              {mark.icon}
            </span>)}
        </span>
      )}
    </span>
  );
}
