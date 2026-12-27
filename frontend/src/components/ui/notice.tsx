import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";

/** One line across the top of a page about all of it: what is so, in bold, and what it means. */
export function Notice({ title, action, children, className }: {
  title: ReactNode;
  action?: ReactNode;
  children?: ReactNode;
  className?: string;
}) {
  return (
    <div role="status" data-notice className={cn("flex min-w-0 flex-wrap items-center",
      "gap-x-3.5 gap-y-1.5 rounded-control bg-muted px-3.5 py-2.5 text-table",
      "[[data-notice]+&]:mt-2", className)}>
      <strong className="font-semibold">{title}</strong>
      {children && <span className="min-w-0">{children}</span>}
      {action}
    </div>
  );
}

type QuoteNoticeProps =
  | {
    kind: "delayed";
    /** How late the prices are; without it the notice only says that they are. */
    minutes?: number | null;
    /** The time of the prices shown, formatted. */
    asOf: string;
    onRefresh?: () => void;
    refreshing?: boolean;
  }
  | {
    kind: "closed";
    /** The session whose close is shown, and when the next one opens, formatted. */
    day: string;
    next?: string | null;
  };

/** The prices of the page are late, or the market is closed today. The page decides which holds. */
export function QuoteNotice(props: QuoteNoticeProps) {
  const { t } = useTranslation();
  if (props.kind === "closed") return (
    <Notice title={t("ui.notice.closed")}>
      {props.next ? t("ui.notice.closed_next", { day: props.day, next: props.next })
        : t("ui.notice.closed_day", { day: props.day })}
    </Notice>
  );
  const { minutes, asOf, onRefresh, refreshing } = props;
  return (
    <Notice
      title={minutes == null ? t("ui.notice.delayed") : t("ui.notice.delayed_by", { minutes })}
      action={onRefresh && (
        <Button variant="link" size="control" onClick={onRefresh} disabled={refreshing}
          className="-my-1.5 px-0 font-medium underline">{t("ui.notice.refresh")}</Button>
      )}>
      {t("ui.notice.delayed_as_of", { time: asOf })}
    </Notice>
  );
}
