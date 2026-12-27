import { useQuery } from "@tanstack/react-query";
import { client, unwrap } from "./api-client";
import { useOpened } from "./firstScreen";
import { pollInterval, usePageVisible } from "./refresh";

export const ACTIVE_TASKS = ["QUEUED", "RUNNING", "PAUSE_REQUESTED", "CANCEL_REQUESTED", "RETRY_WAIT", "WAITING"];

/** The reader's own tasks; the shell's count waits until the first page has its data. */
export function useMyBatches(category: string, enabled = true) {
  const visible = usePageVisible();
  const opened = useOpened();
  return useQuery({
    queryKey: ["my-tasks", category],
    queryFn: () => unwrap(client.GET("/api/v1/batches", { params: { query: { category, view: "personal" } } })),
    enabled: enabled && opened,
    // The list holds summaries; any action refetches it at once (main.tsx).
    refetchInterval: (query) => {
      const running = query.state.data?.items.some((batch) => ACTIVE_TASKS.includes(batch.status));
      return pollInterval(visible, !!running, 5_000);
    },
  });
}
