import { useTranslation } from "react-i18next";
import { LoaderCircle } from "lucide-react";
import { tm } from "@/i18n";
import { cn } from "@/lib/utils";
import type { Windows } from "@/lib/windows";
import { Button } from "@/components/ui/button";

type NoteProps = { text: string; retry: () => void; className?: string; compact?: boolean };

export function PriceWaitNote({ text, retry, className, compact = false }: NoteProps) {
  const { t } = useTranslation();
  return <p data-wait-note role="status"
    className={cn("flex items-center gap-x-2 text-xs text-warn",
      compact ? "min-w-0 flex-1" : "flex-wrap", className)}>
    <span title={text} className={compact ? "truncate" : undefined}>{text}</span>
    <Button variant="link" size="xs" className="h-auto shrink-0 px-0" onClick={retry}>{t("ui.view.retry")}</Button>
  </p>;
}

/**
 * In place of a chart whose prices are not here: that they are being fetched; that asking for
 * them failed or takes long, with a retry; for a reader who asks for none, that none are saved;
 * else why there are none.
 */
export function ChartWait({ ticker, status, reason, windows, asks }: {
  ticker: string | null | undefined; status: string | undefined; reason?: string | null;
  windows: Pick<Windows, "stalled" | "error" | "retry">; asks: boolean;
}) {
  const { t } = useTranslation();
  if (status === "not_fetched" && !asks) return t("ui.window.not_fetched");
  if (status !== "fetching" && status !== "not_fetched") return tm(reason) || t("ui.window.unavailable");
  if (windows.error || windows.stalled) return <WindowWaitNote windows={windows} />;
  return (
    <span className="inline-flex items-center gap-2">
      <LoaderCircle className="size-4 motion-safe:animate-spin" />
      {t("ui.entity.chart_fetching", { ticker })}
    </span>
  );
}

export function WindowWaitNote({ windows, className, compact }: {
  windows: Pick<Windows, "stalled" | "error" | "retry">; className?: string; compact?: boolean;
}) {
  const { t } = useTranslation();
  return windows.error || windows.stalled
    ? <PriceWaitNote text={windows.error?.message ?? t("ui.window.stalled")}
      retry={windows.retry} className={className} compact={compact}/>
    : null;
}

/** The same over the foot of the page's window: it comes and goes without moving the rows. */
export function FloatingWaitNote(props: Pick<NoteProps, "text" | "retry">) {
  return <div className="pointer-events-none sticky bottom-4 z-20 flex h-0 items-end justify-center">
    <PriceWaitNote {...props} className="pointer-events-auto rounded-control bg-popover px-3 py-2 shadow-md" />
  </div>;
}

export function FloatingWindowNote({ windows }: { windows: Pick<Windows, "stalled" | "error" | "retry"> }) {
  const { t } = useTranslation();
  return windows.error || windows.stalled
    ? <FloatingWaitNote text={windows.error?.message ?? t("ui.window.stalled")} retry={windows.retry} /> : null;
}
