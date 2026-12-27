import { useState, type ReactNode } from "react";
import { cn } from "@/lib/utils";
import { PageFrame } from "@/lib/pageWidth";

/** A part of a skeleton that may have nothing in it, or a component that draws nothing: then it
 * takes no room, nor a gap before the next. */
export function Slot({ name, className, children }: {
  name: string; className?: string; children?: ReactNode;
}) {
  return <div data-slot={name} className={cn("min-w-0 empty:hidden", className)}>{children}</div>;
}

/**
 * What the skeletons share: the page's margins, the gaps between its parts, at least the height
 * of the window, and the container whose width decides how the parts are arranged (page-mid … in
 * index.css). The shell gives a page with a skeleton its whole width. The window scrolls, never
 * the page itself.
 */
export function Frame({ layout, className, children }: {
  layout: string; className?: string; children: ReactNode;
}) {
  // Kept as state: its parts look at it before a ref would be set.
  const [body, setBody] = useState<HTMLElement | null>(null);
  return (
    <div data-layout={layout} className="@container/page">
      <PageFrame.Provider value={body}>
        <div ref={setBody} data-layout-body className={cn(
          "flex min-h-(--page-h) flex-col gap-blocks px-3.5 pt-(--page-py) pb-[22px]",
          "page-mid:px-(--page-px) page-wide:px-(--page-px) page-wide:pb-(--page-pb)",
          "[--page:narrow] page-mid:[--page:mid] page-wide:[--page:wide]",
          "page-roomy:[--page:roomy] page-huge:[--page:huge]", className)}>
          {children}
        </div>
      </PageFrame.Provider>
    </div>
  );
}
