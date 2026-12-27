import { useTranslation } from "react-i18next";
import { tm } from "@/i18n";
import { Notice } from "@/components/ui/notice";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState, ErrorState, ProgressState, RetryButton } from "@/components/ui/states";

/**
 * The result area while a saved analysis is read: a skeleton that gains
 * "still loading" with a retry after 10 seconds, the missing-analysis next
 * step, or the server's error with a retry. The slow-load retry stays
 * enabled while the read is in flight: it restarts that read.
 */
export function ResultLoading({ error, missing, notFound, retry, retrying }: {
  error: Error | null;
  missing: boolean;
  notFound: string;
  retry: () => void;
  retrying: boolean;
}) {
  const { t } = useTranslation();
  if (missing) return <EmptyState title={notFound} />;
  if (error) return <ErrorState error={error} retry={retry} retrying={retrying} />;
  const again = <RetryButton retry={retry} />;
  return (
    <ProgressState label={t("ui.view.still_loading")} action={again}>
      <div className="space-y-3">
        <Skeleton className="h-16 w-full" />
        <Skeleton className="h-64 w-full" />
        <Skeleton className="h-40 w-full" />
      </div>
    </ProgressState>
  );
}

/** A finished analysis without results: why, per ticker, in the server's words. */
export function NoResults({ items }: { items: { symbol: string; wait_reason?: string | null }[] }) {
  const { t } = useTranslation();
  const reasons = items.flatMap((item) => (
    item.wait_reason ? [`${item.symbol}: ${tm(item.wait_reason)}`] : []
  ));
  return <Notice title={t("ui.analysis.no_results")}>{reasons.join(" ")}</Notice>;
}
