import type { ReactNode } from "react";
import * as m from "motion/react-m";
import { moving } from "@/lib/motion";
import { Figure, FigureSkeleton, InConclusion } from "@/components/ui/figure";
import { Skeleton } from "@/components/ui/skeleton";
import type { StatTileItem } from "@/components/ui/stat-tiles";

/**
 * The answer before anything else: one sentence and two to four key figures beside it, or under
 * it where they do not fit. A new result (`id`) fades in. `extra` adds the figures of other
 * features (StatTile elements) to the same row.
 */
export function Conclusion({ id, figures = [], extra, note, action, children }: {
  /** What the sentence is about: its change fades the block in once. */
  id?: string;
  figures?: readonly StatTileItem[];
  extra?: ReactNode;
  /** One gray line under the sentence: the sample, the years, a reminder. */
  note?: ReactNode;
  /** A button that belongs to the sentence, such as "Change conditions". */
  action?: ReactNode;
  children: ReactNode;
}) {
  return (
    <m.section key={id} data-conclusion initial={{ opacity: 0.2 }} animate={{ opacity: 1 }}
      transition={moving("page")} className="@container w-full min-w-0 pt-1 pb-2">
      <div className="flex flex-col gap-x-10 gap-y-4 @min-[1000px]:flex-row @min-[1000px]:items-end">
        <div className="min-w-0 flex-1">
          <p data-result-headline=""
            className="max-w-[26em] text-answer font-semibold tracking-tight text-pretty">
            {children}
          </p>
          {(note || action) && (
            <div className={"mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-caption "
              + "text-muted-foreground"}>
              {note}
              {action}
            </div>
          )}
        </div>
        {(figures.length > 0 || extra) && (
          <InConclusion value>
            {/* Beside the sentence it takes at most three fifths, so more figures wrap. */}
            <div data-stat-tiles=""
              className="flex flex-wrap gap-x-7 gap-y-3 empty:hidden @min-[1000px]:max-w-3/5">
              {figures.map(({ key, ...figure }) => <Figure key={key} id={key} {...figure} />)}
              {extra}
            </div>
          </InConclusion>
        )}
      </div>
    </m.section>
  );
}

/** Its place while the answer is read: as many lines as the sentence usually takes, the line under
 * it (``note``) and the figures it will have, so what stands below does not move when it comes. */
export function ConclusionSkeleton({ lines = 1, figures = 0, detail = false, note = false }: {
  lines?: number;
  figures?: number;
  /** The figures have a gray line under them. */
  detail?: boolean;
  note?: boolean;
}) {
  return (
    <div aria-hidden data-conclusion-skeleton className="@container w-full min-w-0 pt-1 pb-2">
      <div className="flex flex-col gap-x-10 gap-y-4 @min-[1000px]:flex-row @min-[1000px]:items-end">
        <div className="min-w-0 flex-1">
          <div className="max-w-[26em] text-answer">
            {Array.from({ length: lines }, (_, line) => <Skeleton key={line} className="h-[1lh]" />)}
          </div>
          {note && <div className="mt-1.5 text-caption"><Skeleton className="h-[1lh] max-w-[30em]" /></div>}
        </div>
        {figures > 0 && (
          <div className="flex flex-wrap gap-x-7 gap-y-3 @min-[1000px]:max-w-3/5">
            {Array.from({ length: figures }, (_, index) => <FigureSkeleton key={index} detail={detail} />)}
          </div>
        )}
      </div>
    </div>
  );
}
