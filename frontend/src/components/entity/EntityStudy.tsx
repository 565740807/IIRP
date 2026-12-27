import { createContext, useContext, type ComponentProps, type ReactNode } from "react";
import { StudyLayout } from "@/components/layout/study-layout";
import type { PageTime } from "@/components/layout/page-head";

/** What a view adds to the head of its page: the time of its data and what can be done. */
export type StudyHead = { time?: PageTime; actions?: ReactNode };

/** The head of a view that takes a stock's or an instrument's whole page: the way back to it and
 * the views beside this one. The page draws it; the view says what goes into it. */
export const EntityStudyHead = createContext<((own: StudyHead) => ReactNode) | null>(null);

/** The time in its full wording, for a place of its own. */
export const fullTime = (time: PageTime): ReactNode =>
  typeof time === "object" && time !== null && "full" in time ? time.full : time;

/** The same under a head that is not the view's: its time and what can be done, on a line. */
function Line({ time, actions }: StudyHead) {
  const said = fullTime(time);
  if (!said && !actions) return null;
  return (
    <div className="flex min-w-0 flex-wrap items-center justify-end gap-2">
      <span className="min-w-0 text-caption text-muted-foreground">{said}</span>{actions}
    </div>
  );
}

/** A view of a stock or an instrument as wide as the page, under the page's own head. */
export function EntityStudy({ time, actions, ...study }:
  StudyHead & Omit<ComponentProps<typeof StudyLayout>, "head">) {
  const head = useContext(EntityStudyHead);
  return <StudyLayout {...study} head={head ? head({ time, actions }) : <Line time={time} actions={actions} />} />;
}
