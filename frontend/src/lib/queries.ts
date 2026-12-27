import { queryOptions, useQueryClient, type QueryKey } from "@tanstack/react-query";
import { client, unwrap } from "@/lib/api-client";

/** Saved home quotes plus the browser refresh intervals (local read only). */
export const homeQuery = queryOptions({
  queryKey: ["home"],
  queryFn: () => unwrap(client.GET("/api/v1/home")),
});

/**
 * Read the queries under ``queryKey`` again from the start. ``refetch`` joins a
 * first read that is still running, so a retry offered while one is slow drops
 * that read first.
 */
export function useRestart(queryKey: QueryKey) {
  const queryClient = useQueryClient();
  return () => void queryClient.cancelQueries({ queryKey })
    .then(() => queryClient.refetchQueries({ queryKey, type: "active" }));
}
