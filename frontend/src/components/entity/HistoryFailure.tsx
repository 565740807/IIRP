import { ErrorState, RefreshError } from "@/components/ui/states";
import type { EntityHistoryRead } from "./useEntityHistory";

/** A failed read of the trades: a block of its own when nothing is shown, else one line over the
 * trades read before. */
export function HistoryFailure({ read: { history, data } }: { read: EntityHistoryRead }) {
  if (!history.error) return null;
  if (data) return <p className="text-xs"><RefreshError error={history.error} className="text-warn" /></p>;
  return <ErrorState error={history.error} retry={() => void history.refetch()}
    retrying={history.isFetching} />;
}
