import { useEffect, useRef } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Globe, LoaderCircle } from "lucide-react";
import { tm } from "@/i18n";
import { useMaySave } from "@/lib/access";
import { client, unwrap } from "@/lib/api-client";
import { formatDay, formatEt } from "@/lib/format";
import type { PageKind, Range } from "@/lib/insiderPrefs";
import { Button } from "@/components/ui/button";
import { IconButton } from "@/components/ui/icon-button";

/** An entity's fetch from SEC: starts it, and follows it until the filings are parsed. */
export function useSecFetch({ kind, id, name, range }: {
  kind: PageKind; id: string; name: string; range: Range;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const state = useQuery({
    queryKey: ["entity-fetch", kind, id],
    queryFn: () => unwrap(client.GET("/api/v1/insider/fetch/{kind}/{cik}", { params: { path: { kind, cik: id } } })),
    refetchInterval: (query) => (["QUEUED", "RUNNING", "RETRY_WAIT"].includes(query.state.data?.fetch?.status ?? "") ? 2000 : false),
  });
  const fetch = state.data?.fetch;
  const running = !!fetch && ["QUEUED", "RUNNING", "RETRY_WAIT"].includes(fetch.status);
  const previous = useRef(running);
  useEffect(() => {
    // Parsed filings change the history: read it again.
    if (previous.current && !running) void queryClient.invalidateQueries({ queryKey: ["entity", kind, id] });
    if (running) void queryClient.invalidateQueries({ queryKey: ["entity", kind, id] });
    previous.current = running;
  }, [running, fetch?.parsed, kind, id, queryClient]);
  const start = useMutation({
    mutationFn: () =>
      unwrap(client.POST("/api/v1/insider/fetch", {
        body: {
          cik: id, kind, name,
          ...(range.mode === "months" ? { months: range.months } : range.mode === "dates" ? { start_date: range.start } : {}),
        },
      })),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["entity-fetch", kind, id] }),
  });
  const scope = range.mode === "months"
    ? t("ui.entity.scope.months_short", { count: range.months })
    : range.mode === "dates" ? formatDay(range.start)
      : t("ui.entity.scope.months_short", { count: 6 });
  return { fetch, running, start, scope };
}

export type SecFetchState = ReturnType<typeof useSecFetch>;

/** "Fetching SEC filings: 12/40", or how the last fetch ended; null before any. */
export function useFetchWords({ fetch, running }: SecFetchState) {
  const { t } = useTranslation();
  if (!fetch) return null;
  if (running) return fetch.discovered == null ? t("ui.entity.fetch.listing")
    : t("ui.entity.fetch.progress", { parsed: fetch.parsed ?? 0, total: fetch.discovered });
  return t(fetch.status === "SUCCEEDED" ? "ui.entity.fetch.done" : "ui.entity.fetch.partial", {
    time: formatEt(fetch.created_at), start: formatDay(fetch.start_date),
  });
}

/**
 * The page's SEC button, or the progress while a fetch runs: an icon, or the main button in words
 * of a company never fetched. A guest without an identity sees the progress only.
 */
export function SecButton({ state, missing = false }: { state: SecFetchState; missing?: boolean }) {
  const { t } = useTranslation();
  const maySave = useMaySave();
  const words = useFetchWords(state);
  const { running, start, scope } = state;
  if (running) return (
    <span role="status" className="inline-flex h-control items-center gap-1.5 text-table text-muted-foreground">
      <LoaderCircle className="size-3.5 motion-safe:animate-spin" aria-hidden />{words}
    </span>
  );
  if (!maySave) return null;
  const icon = start.isPending ? <LoaderCircle className="motion-safe:animate-spin" /> : <Globe />;
  return <>
    {missing ? (
      <Button size="control" onClick={() => start.mutate()} disabled={start.isPending} data-sec-fetch>
        {icon}{t("ui.entity.fetch.missing_button")}
      </Button>
    ) : (
      <IconButton label={t("ui.entity.fetch.button", { range: scope })} onClick={() => start.mutate()}
        disabled={start.isPending} data-sec-fetch>{icon}</IconButton>
    )}
    {start.error && <span role="alert" className="text-table text-destructive">{start.error.message}</span>}
  </>;
}

/**
 * SEC fetch of this entity: start it, and show progress until the filings are parsed. A guest
 * without an identity sees the progress only.
 */
export function SecFetch({ kind, id, name, range, missing = false }: {
  kind: PageKind; id: string; name: string; range: Range; missing?: boolean;
}) {
  const { t } = useTranslation();
  const maySave = useMaySave();
  const state = useSecFetch({ kind, id, name, range });
  const { fetch, running, start, scope } = state;
  const words = useFetchWords(state);
  const buttonLabel = missing ? t("ui.entity.fetch.missing_button")
    : t("ui.entity.fetch.button", { range: scope });
  return (
    <div className="flex items-center gap-2 text-xs text-muted-foreground">
      {running ? (
        <span className="inline-flex items-center gap-1.5 rounded bg-secondary px-2 py-1 text-foreground">
          <LoaderCircle className="size-3.5 motion-safe:animate-spin" />
          {words}
        </span>
      ) : fetch ? (
        <span title={tm(fetch.error) || undefined}>
          {words}
        </span>
      ) : (
        <span>{t(missing ? "ui.entity.fetch.missing_local" : "ui.entity.fetch.local_only",
          { cik: id })}</span>
      )}
      {!running && maySave && (
        <Button size="xs" variant={missing ? "default" : "outline"}
          onClick={() => start.mutate()} disabled={start.isPending}>
          {start.isPending ? <LoaderCircle className="motion-safe:animate-spin" /> : <Globe />}
          {buttonLabel}
        </Button>
      )}
      {start.error && <span className="text-destructive">{start.error.message}</span>}
    </div>
  );
}
