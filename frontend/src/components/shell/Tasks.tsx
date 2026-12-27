import { useRef, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { LoaderCircle } from "lucide-react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { client, unwrap, type Schemas } from "@/lib/api-client";
import { tm } from "@/i18n";
import { formatAgo } from "@/lib/format";
import { ACTIVE_TASKS as ACTIVE, useMyBatches } from "@/lib/personalTasks";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { ReadState } from "@/components/ui/read-state";
import { Segmented } from "@/components/ui/segmented";
import { Tag } from "@/components/ui/tag";

type Batch = Schemas["BatchSummary"];
type Action = Schemas["BatchAction"]["action"];
/** Controls a batch offers in its state (same rules as the Data page). */
export function actions(status: string): Action[] {
  return [
    ...(["QUEUED", "RUNNING", "RETRY_WAIT", "WAITING"].includes(status) ? ["pause" as const] : []),
    ...(status === "PAUSED" ? ["resume" as const] : []),
    ...(["FAILED", "PARTIAL"].includes(status) ? ["retry_failed" as const] : []),
    ...([...ACTIVE, "PAUSED", "PARTIAL"].includes(status) && status !== "CANCEL_REQUESTED" ? ["cancel" as const] : []),
  ];
}

/** Said after a pause: the task now waits under "Needs attention", with a way there. */
export function PausedNotice({ onShow }: { onShow: () => void }) {
  const { t } = useTranslation();
  return (
    <p role="status" data-paused-notice
      className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-control bg-muted px-3 py-0.5 text-table">
      <span>{t("ui.tasks.paused_notice")}</span>
      <Button size="control" variant="link" className="px-0" onClick={onShow}>
        {t("ui.tasks.paused_show")}
      </Button>
    </p>
  );
}

export function resultHref(batch: Batch) {
  if (!batch.analysis_id) return null;
  const purpose = batch.kind === "event_dates"
    ? batch.params.event_kind === "earnings" ? "earnings" : "events"
    : String(batch.params.purpose ?? "monthly");
  const kind = ["monthly", "interval", "earnings", "events"].includes(purpose) ? purpose : "monthly";
  // Monthly and interval pages read ?id=; the event pages still read ?a=.
  return `/analysis/${kind}?${kind === "monthly" || kind === "interval" ? "id" : "a"}=${batch.analysis_id}`;
}

function TaskRow({ batch, onNavigate, onDismiss, onPaused }: {
  batch: Batch; onNavigate: () => void; onDismiss?: () => void; onPaused: () => void;
}) {
  const { t } = useTranslation();
  const control = useMutation({
    mutationFn: (action: Action) =>
      unwrap(client.POST("/api/v1/batches/{batch_id}/actions", {
        params: { path: { batch_id: batch.id } },
        body: { action },
      })),
    onSuccess: (_result, action) => { if (action === "pause") onPaused(); },
  });
  const stage = batch.stage ?? batch.wait_reason;
  const href = resultHref(batch);
  const status = batch.activity_status ?? batch.status;
  return (
    <li className="py-3">
      <div className="flex items-start gap-2">
        <p className="min-w-0 flex-1 text-body leading-snug font-medium break-words">{tm(batch.title)}</p>
        <Tag className="shrink-0">
          {ACTIVE.includes(status) && status !== "WAITING" && <LoaderCircle className="motion-safe:animate-spin" />}
          {t(`ui.status.${status}`, { defaultValue: status })}
        </Tag>
      </div>
      <p className="mt-1 text-caption text-muted-foreground">
        {[
          batch.trigger === "automatic" ? t("ui.tasks.automatic") : null,
          batch.scopes_total
            ? t("ui.tasks.progress", { done: batch.scopes_ready, total: batch.scopes_total })
            : null,
          stage ? tm(String(stage)) : null,
        ].filter(Boolean).join(" · ")}
      </p>
      {control.error && <p className="mt-1 text-caption text-destructive">{control.error.message}</p>}
      <div className="mt-2 flex flex-wrap items-center gap-1">
        {actions(batch.status).map((action) => (
          <Button key={action} size="control" variant="outline" disabled={control.isPending} onClick={() => control.mutate(action)}>
            {t(`ui.tasks.action.${action}`)}
          </Button>
        ))}
        {href && (
          <Button asChild size="control" variant="ghost">
            <Link to={href} onClick={onNavigate}>{t("ui.tasks.open_result")}</Link>
          </Button>
        )}
        {/* Dismiss wraps with the time onto its own line instead of squeezing the controls. */}
        <div className="ml-auto flex shrink-0 items-center gap-1">
          {onDismiss && (
            <Button size="control" variant="ghost" data-dismiss={batch.id} onClick={onDismiss}
              aria-label={t("ui.tasks.dismiss_label", { title: tm(batch.title) })}>
              {t("ui.tasks.dismiss")}
            </Button>
          )}
          <span className="text-caption text-muted-foreground">{formatAgo(batch.updated_at)}</span>
        </div>
      </div>
    </li>
  );
}

/** Top-bar entry for the reader's own tasks, with a drawer of active and attention items. */
export function TaskPanel({ open, onOpenChange: setOpen, initialCategory }: {
  open: boolean; onOpenChange: (open: boolean) => void; initialCategory: "active" | "attention";
}) {
  const { t } = useTranslation();
  const [category, setCategory] = useState<"active" | "attention">(initialCategory);
  const [paused, setPaused] = useState(false);
  const summary = useMyBatches("active");
  const list = useMyBatches(category, open);
  const counts = summary.data?.counts ?? {};
  const running = (counts.running ?? 0) + (counts.waiting ?? 0);
  const attention = counts.attention ?? 0;
  const panel = useRef<HTMLDivElement>(null);
  // Dismissing only moves items into history; the batches and their results stay.
  const dismiss = useMutation({
    mutationFn: (batches: Batch[]) => unwrap(client.POST("/api/v1/batches/dismissals", {
      body: {
        items: batches.map((batch) => ({ batch_id: batch.id, updated_at: batch.updated_at })),
      },
    })),
    // Repeating a dismissal is harmless, so the buttons stay enabled and can take focus.
    onSuccess: (result, batches) => {
      // An item that changed meanwhile stays in its new state; focus stays where it was.
      if (result.dismissed < batches.length) return;
      // Focus moves to the next item (else the previous one), or to the tab once none is left.
      const ids = batches.map((batch) => batch.id);
      const items = list.data?.items ?? [];
      const rest = items.filter((batch) => !ids.includes(batch.id));
      const next = rest[Math.min(items.findIndex((batch) => batch.id === ids[0]), rest.length - 1)];
      const find = (selector: string) => panel.current?.querySelector<HTMLElement>(selector);
      const target = next && find(`[data-dismiss="${next.id}"]`);
      (target ?? find('[data-value="attention"]'))?.focus();
    },
  });
  const items = list.data?.items ?? [];
  const kept = dismiss.data && dismiss.variables
    ? dismiss.variables.length - dismiss.data.dismissed : 0;
  const close = (next: boolean) => {
    if (!next) {
      dismiss.reset();
      setPaused(false);
    }
    setOpen(next);
  };
  return (
    <>
      <Sheet open={open} onOpenChange={close}>
        <SheetContent width="420px">
          <SheetHeader>
            <SheetTitle>{t("ui.tasks.title")}</SheetTitle>
            <SheetDescription>{t("ui.tasks.description")}</SheetDescription>
          </SheetHeader>
          <div ref={panel} className="flex min-h-0 flex-1 flex-col gap-3 px-4 pb-4">
            <div className="flex flex-wrap items-center gap-2">
              <Segmented label={t("ui.tasks.title")} value={category} options={[
                { value: "active", label: `${t("ui.tasks.active")} ${running || ""}` },
                { value: "attention", label: `${t("ui.tasks.attention")} ${attention || ""}` },
              ]} onValue={(value) => {
                dismiss.reset();
                setPaused(false);
                setCategory(value);
              }} />
              {category === "attention" && items.length > 0 && (
                <Button size="control" variant="ghost" className="ml-auto"
                  aria-label={t("ui.tasks.dismiss_all_label", { count: items.length })}
                  onClick={() => dismiss.mutate(items)}>
                  {t("ui.tasks.dismiss_all")}
                </Button>
              )}
            </div>
            {dismiss.error && <p className="text-table text-destructive">{dismiss.error.message}</p>}
            {paused && category === "active" && (
              <PausedNotice onShow={() => {
                setPaused(false);
                setCategory("attention");
              }} />
            )}
            {kept > 0 && (
              <p role="status" data-dismiss-kept className="text-caption text-muted-foreground">
                {t("ui.tasks.dismiss_changed", { count: kept })}
              </p>
            )}
            <div className="min-h-0 flex-1 overflow-y-auto">
              <ReadState read={list} skeleton="list" empty={(data) => !data.items.length && { title: t(`ui.tasks.empty.${category}`) }}>
                {(data) => (
                  <ul className="divide-y">
                    {data.items.map((batch) => (
                      <TaskRow key={batch.id} batch={batch} onNavigate={() => close(false)}
                        onPaused={() => setPaused(true)}
                        onDismiss={category === "attention" ? () => dismiss.mutate([batch]) : undefined} />
                    ))}
                  </ul>
                )}
              </ReadState>
            </div>
            <Button asChild size="control" variant="outline" className="w-full">
              <Link to="/data?tab=tasks" onClick={() => close(false)}>{t("ui.tasks.open_data")}</Link>
            </Button>
          </div>
        </SheetContent>
      </Sheet>
    </>
  );
}
