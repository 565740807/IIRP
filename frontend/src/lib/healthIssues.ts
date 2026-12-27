import { useQuery } from "@tanstack/react-query";
import { useGuest } from "@/lib/access";
import { client, unwrap } from "@/lib/api-client";
import { useFirstScreenReady } from "@/lib/firstScreen";

/** Where a problem stands on the settings page: inside the health block, by its key. */
export const healthAnchor = (key: string) => `data-health/${key}`;

/**
 * The critical problems of the collection health check (worker offline, database unreadable,
 * coordinator stalled, or a warning standing for a day), with their messages; other warnings and notes
 * stay on the data page. Shares the data page's query: read once by the shell and refreshed by
 * that page's own polling while it is open, so no new polling starts. The owner's only.
 */
export function useHealthIssues(): { key: string; message: string }[] {
  const ready = useFirstScreenReady();
  const guest = useGuest();
  const health = useQuery({
    queryKey: ["system-health"],
    queryFn: () => unwrap(client.GET("/api/v1/system/health")),
    staleTime: 5 * 60_000,
    enabled: ready && !guest,
  });
  // The bar sits outside the page's recovery boundary: an answer of an unexpected shape
  // shows no mark rather than failing the whole shell.
  const groups: unknown = health.data?.groups;
  return Array.isArray(groups) ? groups.filter((group) => group?.severity === "critical")
    .map((group) => ({ key: String(group.key ?? ""), message: String(group.message ?? "") })) : [];
}
