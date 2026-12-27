import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { CheckCircle2, CircleAlert, Info, LoaderCircle, RotateCw, Terminal, TriangleAlert } from "lucide-react";
import { tm } from "@/i18n";
import { client, unwrap, type Schemas } from "@/lib/api-client";
import { formatAgo, formatEt, formatLocal, formatNumber } from "@/lib/format";
import { healthAnchor } from "@/lib/healthIssues";
import { useKeptHeight } from "@/lib/keptHeight";
import { usePageVisible } from "@/lib/refresh";
import { SecContactDialog } from "@/components/shell/SecContact";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { ReadState } from "@/components/ui/read-state";
import { Skeleton } from "@/components/ui/skeleton";

type State = Schemas["HealthOutput"];
type Group = Schemas["HealthGroup"];
type Count = Schemas["HealthCount"];

const MARK = {
  critical: <CircleAlert className="size-4 text-destructive" aria-hidden />,
  warning: <TriangleAlert className="size-4 text-warn" aria-hidden />,
  info: <Info className="size-4 text-muted-foreground" aria-hidden />,
};

/** Database incidents of the last day or week; a count whose older records were cut is a lower bound. */
function IncidentCounts({ counts }: { counts?: Count[] }) {
  const { t } = useTranslation();
  // Answers from before the counts existed have none.
  if (!counts?.length) return null;
  return (
    <p data-health-counts className="mt-3 flex flex-wrap gap-x-3 border-t pt-2.5 text-caption text-muted-foreground">
      <span className="font-medium">{t("ui.health.counts")}</span>
      {counts.map((item) => {
        const value = formatNumber(item.count, 0);
        return (
          <span key={item.kind}>
            {t(`ui.health.count.${item.kind}`, {
              value: item.complete ? value : t("ui.health.count.partial", { value }),
              hours: item.hours,
              days: item.hours / 24,
            })}
          </span>
        );
      })}
    </p>
  );
}

/** What to do about a problem whose message does not say it: by its kind, else by its action. */
function useTodo() {
  const { t } = useTranslation();
  return ({ key, action }: Group) => {
    const kind = key.split("|")[0];
    if (action?.kind === "command")
      return t(`ui.health.command.${kind}`, { defaultValue: t("ui.health.command.default") });
    return t(`ui.health.todo.${kind}`, { defaultValue: action ? t(`ui.health.todo.${action.kind}`, { defaultValue: "" }) : "" });
  };
}

function Problem({ group, retrying, onRetry, onContact }: {
  group: Group; retrying: string | null; onRetry: (key: string) => void; onContact: () => void;
}) {
  const { t } = useTranslation();
  const todo = useTodo()(group);
  const { action } = group;
  return (
    <li id={healthAnchor(group.key)} tabIndex={-1} data-health-problem={group.severity}
      className={"flex scroll-mt-[calc(var(--bar-height)+1rem)] flex-wrap items-center gap-x-3 gap-y-2 rounded-control "
        + "py-2.5 text-body outline-none data-[highlight]:ring-2 data-[highlight]:ring-primary"}>
      <div className="flex min-w-0 flex-[1_1_20rem] gap-2.5">
        <span className="mt-0.5 shrink-0">{MARK[group.severity as keyof typeof MARK] ?? MARK.warning}</span>
        <div className="min-w-0 break-words">
          <p>{tm(group.message)}</p>
          {todo && <p className="text-caption text-muted-foreground" data-health-todo>{todo}</p>}
          {action?.kind === "command" && (
            <code className="mt-1 inline-flex max-w-full items-center gap-1.5 rounded-sm bg-muted px-1.5 text-table">
              <Terminal className="size-3.5 shrink-0" aria-hidden />{action.value}
            </code>
          )}
          {group.since && (
            <p className="text-caption text-muted-foreground">{t("ui.health.since", { time: formatAgo(group.since) })}</p>
          )}
        </div>
      </div>
      {action?.kind === "retry" && (
        <Button size="control" variant="outline" disabled={retrying !== null} onClick={() => onRetry(action.value!)}>
          {retrying === action.value ? <LoaderCircle className="motion-safe:animate-spin" /> : <RotateCw />}
          {t("ui.health.retry")}
        </Button>
      )}
      {action?.kind === "sec_contact" && (
        <Button size="control" variant="outline" onClick={onContact}>{t("ui.sec_contact.add")}</Button>
      )}
      {action?.kind === "tasks" && (
        <Button asChild size="control" variant="outline">
          <Link to={`/data?tab=tasks&kind=${action.value ?? "all"}&category=all`}>{t("ui.health.view_tasks")}</Link>
        </Button>
      )}
    </li>
  );
}

/** Whether everything works, and each problem by its cause with what to do about it. */
function Problems({ data }: { data: State }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [contactOpen, setContactOpen] = useState(false);
  const retry = useMutation({
    mutationFn: (key: string) => unwrap(client.POST("/api/v1/system/health/retry", { body: { key } })),
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: ["system-health"] });
    },
  });
  return (
    <>
      {data.status === "ok" ? (
        <p className="flex items-center gap-2 text-body font-medium">
          <CheckCircle2 className="size-4 text-ok" aria-hidden />{t("ui.health.ok")}
        </p>
      ) : (
        <ul className="-my-2.5 divide-y">
          {data.groups.map((group) => (
            <Problem key={group.key} group={group} retrying={retry.isPending ? retry.variables : null}
              onRetry={retry.mutate} onContact={() => setContactOpen(true)} />
          ))}
        </ul>
      )}
      <IncidentCounts counts={data.counts} />
      {retry.error && <p role="alert" className="mt-2 text-caption text-destructive">{retry.error.message}</p>}
      {retry.data && (
        <p role="status" className="mt-2 text-caption text-muted-foreground">
          {t("ui.health.retried", { count: retry.data.retried })}
        </p>
      )}
      <SecContactDialog open={contactOpen} onOpenChange={setContactOpen} />
    </>
  );
}

/**
 * Answers "is everything working?". While it is read, its outline keeps the height the block had
 * last time, so the one under it stays where it is when it comes.
 */
export function Health() {
  const { t } = useTranslation();
  const visible = usePageVisible();
  const health = useQuery({
    queryKey: ["system-health"],
    queryFn: () => unwrap(client.GET("/api/v1/system/health")),
    refetchInterval: visible ? 30_000 : false,
  });
  const [box, kept] = useKeptHeight<HTMLDivElement>("data-health");
  const { data } = health;
  const issues = data && data.status !== "ok" ? data.groups.length : 0;
  return (
    <Card title={t("ui.data.health")} note={data && (
      <span title={t("ui.time.local", { time: formatLocal(data.checked_at) })}>
        {issues > 0 && <>{t("ui.health.issues", { count: issues })} · </>}
        {t("ui.health.checked", { time: formatEt(data.checked_at) })}
      </span>
    )}>
      <ReadState read={health} skeleton={<Skeleton data-health-loading className="h-5 w-full"
        style={kept ? { height: kept } : undefined} />}>
        {(data) => <div ref={box}><Problems data={data} /></div>}
      </ReadState>
    </Card>
  );
}
