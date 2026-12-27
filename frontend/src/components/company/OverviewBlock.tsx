import type { ReactNode, Ref } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { LoaderCircle } from "lucide-react";
import { cn } from "@/lib/utils";
import type { More } from "@/components/ui/card";

export type { More } from "@/components/ui/card";
export { useUpdating } from "@/lib/updating";

const MORE = "ml-auto shrink-0 whitespace-nowrap text-muted-foreground";

/**
 * One block of a stock's overview: a title, optional controls, and at the top right
 * "… →" to the full view. Its id is the anchor that finds, highlights and focuses it
 * (/companies/…#chart); a long body scrolls inside the block. While it shows what was read
 * before this page opened and reads it again (``updating``), a small mark says so beside the
 * title. Optional features build their overview cards from it too.
 */
export function OverviewBlock({
  id, title, tools, more, updating, className, bodyClassName, bodyRef, children,
}: {
  id: string;
  title: ReactNode;
  tools?: ReactNode;
  more?: More;
  updating?: boolean;
  className?: string;
  bodyClassName?: string;
  bodyRef?: Ref<HTMLDivElement>;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  return (
    <section id={id} data-overview-block aria-labelledby={`${id}-title`} tabIndex={-1}
      className={cn("flex min-h-0 scroll-mt-20 flex-col rounded-lg border bg-card outline-none",
        "data-[highlight]:ring-2 data-[highlight]:ring-primary", className)}>
      <div className="flex min-w-0 items-center gap-2 px-3 pt-2 pb-1 text-xs">
        <h3 id={`${id}-title`} className="shrink-0 text-sm font-medium">{title}</h3>
        {updating && <span data-block-updating title={t("ui.wait.updating")}
          className="inline-flex shrink-0 items-center gap-1 text-muted-foreground">
          <LoaderCircle className="size-3 motion-safe:animate-spin" aria-hidden />
          {t("ui.wait.updating")}</span>}
        {tools}
        {more && (more.to === null
          ? <span data-overview-more={id} aria-disabled="true" className={MORE}>
            {more.label} →</span>
          : <Link to={more.to} state={more.state} data-overview-more={id}
            className={cn(MORE, "hover:text-foreground hover:underline")}>
            {more.label} →
          </Link>)}
      </div>
      <div ref={bodyRef} className={cn("min-h-0 flex-1 overflow-auto px-3 pb-2", bodyClassName)}>{children}</div>
    </section>
  );
}
