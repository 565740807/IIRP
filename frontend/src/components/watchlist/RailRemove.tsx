import { useEffect, useState, type MouseEvent } from "react";
import { useTranslation } from "react-i18next";
import { X } from "lucide-react";
import { inOrder, useWatchOrder, useWatchToggle } from "@/lib/watchlist";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { IconButton } from "@/components/ui/icon-button";

// How long "Removed GEME · Undo" stays.
const UNDO_MS = 6000;

/**
 * The × over the end of a row's small line, clear of its code, marks, price and change. It shows while the row is pointed at or holds the focus; for fingers, a larger one
 * while the list is being edited. It sits beside the row's link and apart from the drag handle, so
 * it neither opens the stock nor starts a move.
 */
export function RemoveButton({ ticker, remove }: {
  ticker: string;
  remove: (event: MouseEvent) => void;
}) {
  const { t } = useTranslation();
  return (
    <IconButton label={t("ui.watchlist.rail.remove", { ticker })} onClick={remove} data-watch-remove={ticker}
      className={cn("absolute top-1/2 right-[calc(var(--rail-price)+1rem)] z-10 size-6 -translate-y-1/2 rounded-md bg-rail opacity-0 group-hover:opacity-100",
        "group-focus-within:opacity-100 focus-visible:opacity-100",
        "touch-input:right-0.5 touch-input:hidden touch-input:size-control",
        "touch-input:opacity-100 touch-input:group-data-editing/rail:inline-grid")}>
      <X className="size-3.5" aria-hidden />
    </IconButton>
  );
}

type Notice = {
  ticker: string;
  // The whole list's order before the removal, for undo.
  order: string[];
  // Settles once the server has the removal: true when it took it.
  done?: Promise<boolean>;
  failed?: "remove" | "undo";
  reason?: string;
};

/**
 * Removing a row: it leaves at once (the list and the panel; a refusal brings it back and
 * says why), and "Removed GEME · Undo" shows for a few seconds. Undo adds the code again
 * and puts it back in its place in the saved order.
 */
export function useRailRemove() {
  const toggle = useWatchToggle();
  const order = useWatchOrder();
  const [notice, setNotice] = useState<Notice | null>(null);
  useEffect(() => {
    if (!notice?.done) return;
    const timer = window.setTimeout(() => setNotice(null), UNDO_MS);
    return () => window.clearTimeout(timer);
  }, [notice]);
  const remove = (ticker: string, all: string[]) => {
    const done = toggle.mutateAsync({ key: ticker, watched: false }).then(() => true,
      (error: Error) => {
        setNotice({ ticker, order: all, failed: "remove", reason: error.message });
        return false;
      });
    setNotice({ ticker, order: all, done });
  };
  const undo = ({ ticker, order: before, done }: Notice) => {
    setNotice(null);
    void done?.then(async (removed) => {
      if (!removed) return;
      const list = await toggle.mutateAsync({ key: ticker, watched: true });
      const now = list.items.map((item) => item.ticker);
      const next = inOrder(list.items, before).map((item) => item.ticker);
      if (next.join() !== now.join()) await order.mutateAsync(next);
    }).catch((error: Error) =>
      setNotice({ ticker, order: before, failed: "undo", reason: error.message }));
  };
  return { remove, notice: notice && <RemoveNotice notice={notice} undo={undo} /> };
}

function RemoveNotice({ notice, undo }: { notice: Notice; undo: (notice: Notice) => void }) {
  const { t } = useTranslation();
  const { ticker, failed, reason } = notice;
  if (failed) {
    return (
      <p role="alert" data-watchlist-remove-error
        className="border-b px-4 py-1.5 text-caption text-destructive">
        {t(`ui.watchlist.rail.${failed}_failed`, { ticker, reason })}
      </p>
    );
  }
  return (
    <p role="status" data-watchlist-removed
      className="flex items-center gap-1.5 border-b px-4 py-1 text-caption text-muted-foreground">
      <span className="min-w-0 truncate">{t("ui.watchlist.rail.removed", { ticker })}</span>
      <span aria-hidden>·</span>
      <Button variant="link" size="xs" onClick={() => undo(notice)} data-watchlist-undo className="px-1 underline">
        {t("ui.watchlist.rail.undo")}
      </Button>
    </p>
  );
}
