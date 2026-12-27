import type { ReactNode } from "react";
import { useText } from "./Case";

export type PageProps = {
  /** Whether a part of the page is there, to see the page without it. */
  has: (part: string) => boolean;
};

/** A page as the application shows it: the top bar over it and, in a wide window, the watched
 * stocks beside it. */
export function Stage({ children }: { children: ReactNode }) {
  const say = useText("Pages");
  return (
    <div data-stage>
      <header className="sticky top-0 z-30 flex h-topbar items-center gap-4 border-b bg-background px-4 text-body">
        <b>IIRP</b><span className="truncate text-muted-foreground">{say("sections")}</span>
      </header>
      <div className="flex">
        <aside className={"sticky top-topbar hidden h-(--page-h) w-rail shrink-0 self-start bg-rail p-4 "
          + "text-table font-semibold min-[1360px]:pointer-fine:block"}>{say("watched")}</aside>
        <main className="min-w-0 flex-1">{children}</main>
      </div>
    </div>
  );
}
