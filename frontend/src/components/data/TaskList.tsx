import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { useLink } from "@/lib/link";
import { useTranslation } from "react-i18next";
import { LoaderCircle } from "lucide-react";
import { tm } from "@/i18n";
import { client, unwrap, type Schemas } from "@/lib/api-client";
import { formatAgo, formatEt } from "@/lib/format";
import { keepAcross } from "@/lib/keepRead";
import { ACTIVE_TASKS } from "@/lib/personalTasks";
import { pollInterval, usePageVisible } from "@/lib/refresh";
import { actions, PausedNotice, resultHref } from "@/components/shell/Tasks";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { DataList, type ListColumn } from "@/components/ui/data-list";
import { FilterRow } from "@/components/ui/filter-row";
import { useListColumns } from "@/components/ui/list-columns";
import { ReadState } from "@/components/ui/read-state";
import { Segmented } from "@/components/ui/segmented";
import { Select } from "@/components/ui/select";
import { ProgressBar } from "@/components/ui/states";
import { Checkbox } from "@/components/ui/switch";
import { Tag } from "@/components/ui/tag";

type Batch = Schemas["BatchSummary"];
type Action = Schemas["BatchAction"]["action"];
const CATEGORIES = ["all", "active", "attention", "history"] as const;
const KINDS = ["all", "sec", "prices", "events", "maintenance"] as const;
const oneOf = <T extends string>(values: readonly T[], value: string | null, fallback: T) =>
  values.find((item) => item === value) ?? fallback;

/** Its title in two lines at most, the full one on hover: titles of ticker lists share their start. */
function Title({ batch }: { batch: Batch }) {
  const { t } = useTranslation();
  const href = resultHref(batch);
  return (
    <div className="min-w-0 py-1">
      <p className="line-clamp-2 font-medium break-words" title={tm(batch.title)}>{tm(batch.title)}</p>
      {batch.wait_reason && (
        <p className="truncate text-caption text-muted-foreground" title={tm(batch.wait_reason)}>{tm(batch.wait_reason)}</p>
      )}
      {href && <Link to={href} className="text-caption underline underline-offset-2">{t("ui.tasks.open_result")}</Link>}
    </div>
  );
}

function Status({ batch }: { batch: Batch }) {
  const { t } = useTranslation();
  const status = batch.activity_status ?? batch.status;
  return (
    <div className="flex min-w-0 flex-col items-start gap-0.5">
      <Tag tone={["FAILED", "PARTIAL"].includes(status) ? "warn" : "neutral"}>
        {ACTIVE_TASKS.includes(status) && status !== "WAITING" && <LoaderCircle className="motion-safe:animate-spin" />}
        {t(`ui.status.${status}`, { defaultValue: status })}
      </Tag>
      {batch.dismissed && <span data-dismissed className="text-caption text-muted-foreground">{t("ui.tasks.dismissed")}</span>}
    </div>
  );
}

function Progress({ batch: { jobs_done: done, jobs_total: total } }: { batch: Batch }) {
  const { t } = useTranslation();
  if (!total) return <span className="text-muted-foreground">—</span>;
  return (
    <div className="grid w-full gap-1">
      <ProgressBar done={done} total={total} />
      <p className="text-caption text-muted-foreground tabular-nums">{t("ui.tasks.progress", { done, total })}</p>
    </div>
  );
}

function useTaskColumns(busy: boolean, control: (batch: Batch, action: Action) => void) {
  const { t } = useTranslation();
  const columns = useMemo((): ListColumn<Batch>[] => [
    { id: "task", head: t("ui.data.col.task"), min: 170, grow: 3, wrap: true, cell: (batch) => <Title batch={batch} /> },
    { id: "type", head: t("ui.data.col.type"), min: 108, priority: 3,
      cell: (batch) => <span className="text-muted-foreground">{t(`ui.data.kind.${batch.kind}`)}</span> },
    { id: "status", head: t("ui.data.col.status"), min: 100, priority: 0, wrap: true, cell: (batch) => <Status batch={batch} /> },
    { id: "progress", head: t("ui.data.col.progress"), min: 112, priority: 1, wrap: true, cell: (batch) => <Progress batch={batch} /> },
    { id: "by", head: t("ui.data.col.by"), min: 60, priority: 4,
      cell: (batch) => <span className="text-muted-foreground">
        {t(batch.trigger === "automatic" ? "ui.tasks.automatic" : "ui.data.by_you")}</span> },
    { id: "updated", head: t("ui.data.col.updated"), min: 84, priority: 2,
      cell: (batch) => <span className="text-muted-foreground tabular-nums"
        title={t("ui.data.created", { time: formatEt(batch.created_at) })}>{formatAgo(batch.updated_at)}</span> },
    { id: "actions", head: <span className="sr-only">{t("ui.data.col.actions")}</span>, label: t("ui.data.col.actions"),
      min: 132, priority: 0, wrap: true, cell: (batch) => (
        <div className="flex flex-wrap justify-end gap-1 py-1">
          {actions(batch.status).map((action) => (
            <Button key={action} size="control" variant="outline" disabled={busy} onClick={() => control(batch, action)}>
              {t(`ui.tasks.action.${action}`)}
            </Button>
          ))}
        </div>
      ) },
  ], [t, busy, control]);
  return useListColumns("data.tasks", columns);
}

const idOf = (batch: Batch) => batch.id;
const NONE: Batch[] = [];

/** Tasks: filtered by state, type and who started them, each paused, resumed, cancelled or tried
 * again in its row. The filters are in the address. */
export function TaskList() {
  const { t } = useTranslation();
  const visible = usePageVisible();
  const [params, changeLink] = useLink();
  const category = oneOf(CATEGORIES, params.get("category"), "active");
  const kind = oneOf(KINDS, params.get("kind"), "all");
  const mine = params.get("by") === "me";
  const [cursors, setCursors] = useState<string[]>([""]);
  useEffect(() => setCursors([""]), [category, kind, mine]);
  const cursor = cursors.at(-1) ?? "";
  const listKey = ["batches", category, kind, mine, cursor];
  const list = useQuery({
    queryKey: listKey,
    queryFn: () => unwrap(client.GET("/api/v1/batches", { params: { query: { category, kind, cursor, view: mine ? "personal" : "all" } } })),
    placeholderData: keepAcross(listKey, 1, 2, 3, 4),
    refetchInterval: (query) => {
      const running = query.state.data?.items.some((batch) => ACTIVE_TASKS.includes(batch.status));
      return pollInterval(visible, !!running, 10_000);
    },
  });
  const control = useMutation({
    mutationFn: ({ id, action }: { id: string; action: Action }) =>
      unwrap(client.POST("/api/v1/batches/{batch_id}/actions", { params: { path: { batch_id: id } }, body: { action } })),
  });
  const { mutate } = control;
  const act = useMemo(() => (batch: Batch, action: Action) => mutate({ id: batch.id, action }), [mutate]);
  const { columns, settings } = useTaskColumns(control.isPending, act);
  // A paused task leaves "Active" for "Needs attention"; the notice says where it went.
  const paused = control.isSuccess && control.variables?.action === "pause" && category !== "attention";
  const choose = (name: string, value: string | null) => {
    control.reset();
    setCursors([""]);
    changeLink((previous) => {
      const next = new URLSearchParams(previous);
      next.set("tab", "tasks");
      if (value === null) next.delete(name);
      else next.set(name, value);
      return next;
    }, { replace: true });
  };
  const next = list.data?.next_cursor;
  return (
    <Card title={t("ui.data.tasks")} updating={list.isFetching && !list.isPending}>
      <div className="grid min-w-0 gap-2.5">
        <FilterRow label={t("ui.filter.label")}
          primary={<Segmented label={t("ui.data.col.status")} value={category} onValue={(value) => choose("category", value)}
            options={CATEGORIES.map((value) => ({ value, label: t(`ui.data.category.${value}`) }))} />}
          facets={<>
            <Select aria-label={t("ui.data.col.type")} value={kind} onValue={(value) => choose("kind", value === "all" ? null : value)}
              options={KINDS.map((value) => ({ value, label: t(`ui.data.kind_filter.${value}`) }))} />
            <Checkbox checked={mine} onChecked={(checked) => choose("by", checked ? "me" : null)}>{t("ui.data.only_mine")}</Checkbox>
          </>}
          end={settings} />
        {control.error && <p role="alert" className="text-caption text-destructive">{control.error.message}</p>}
        {paused && <PausedNotice onShow={() => choose("category", "attention")} />}
        <ReadState read={list} skeleton="list">
          {(data) => <DataList label={t("ui.data.tasks")} rows={data.items ?? NONE} rowId={idOf} columns={columns} dense height="page"
            empty={<p className="py-6 text-center text-body text-muted-foreground">{t(`ui.data.empty.${category}`)}</p>} />}
        </ReadState>
        {(cursors.length > 1 || next) && (
          <div className="flex justify-end gap-2">
            <Button size="control" variant="outline" disabled={cursors.length <= 1}
              onClick={() => setCursors((value) => value.slice(0, -1))}>{t("ui.data.newer")}</Button>
            <Button size="control" variant="outline" disabled={!next || list.isPlaceholderData}
              onClick={() => next && setCursors((value) => [...value, next])}>{t("ui.data.older")}</Button>
          </div>
        )}
      </div>
    </Card>
  );
}
