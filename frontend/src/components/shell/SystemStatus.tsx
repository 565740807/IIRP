import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useState, type ReactNode } from "react";
import { client, unwrap, type Schemas } from "@/lib/api-client";
import { tm } from "@/i18n";
import { formatEt, formatNumber } from "@/lib/format";
import { systemRefreshInterval } from "@/systemRefresh";
import { Card } from "@/components/ui/card";
import { InfoTip } from "@/components/ui/info";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState } from "@/components/ui/states";
import { useKeptHeight } from "@/lib/keptHeight";
import { cn } from "@/lib/utils";

const GIB = 1024 ** 3;
const MIB = 1024 ** 2;

/**
 * Migration heads: one is shown as is; several read as their count and the core chain's head
 * (the one named by number), with every name on hover and behind "Show all".
 */
function Heads({ migration }: { migration: string }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const names = tm(migration).split(/,\s*/).filter(Boolean);
  const core = names.find((name) => /^\d/.test(name));
  if (names.length < 2 || !core) return <>{names.join(", ")}</>;
  return (
    <details data-migration-heads className="group" title={names.join("\n")} onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary className="cursor-pointer list-none [&::-webkit-details-marker]:hidden">
        {t("ui.system.migration_heads", { count: names.length, core })}
        <span className="ml-1.5 text-caption text-muted-foreground group-open:hidden">{t("ui.system.migration_show")}</span>
      </summary>
      {open && <p className="mt-0.5 text-caption text-muted-foreground">{names.join(", ")}</p>}
    </details>
  );
}

function Dot({ ok }: { ok: boolean | null | undefined }) {
  return (
    <span
      aria-hidden
      className={cn("mr-1.5 inline-block size-2 rounded-full", ok ? "bg-ok" : ok === false ? "bg-warn" : "bg-neutral-mark")}
    />
  );
}

function Row({ label, info, wide, children }: {
  label: string; info?: string; wide?: boolean; children: ReactNode;
}) {
  return (
    <div className={cn("min-w-0", wide && "col-span-full")}>
      <dt className="text-caption text-muted-foreground">
        {label}
        {info && <InfoTip className="ml-1">{info}</InfoTip>}
      </dt>
      <dd className="min-w-0 break-words">{children}</dd>
    </div>
  );
}

/** The companies whose SEC company facts are kept: up to date of covered, then the ones not
 * read yet, failing and overdue, and the latest read. */
function SecFacts({ facts }: { facts: Schemas["SecFactsState"] }) {
  const { t } = useTranslation(["data", "settings", "translation"]);
  const parts = [
    t("ui.system.sec_facts_value", { ok: formatNumber(facts.ok, 0), covered: formatNumber(facts.covered, 0) }),
    facts.new > 0 && t("ui.system.sec_facts_new", { count: formatNumber(facts.new, 0) }),
    t("ui.system.sec_facts_failed", { count: formatNumber(facts.failed + facts.partial, 0) }),
    t("ui.system.sec_facts_overdue", { count: formatNumber(facts.overdue, 0) }),
  ].filter(Boolean);
  return (
    <Row label={t("ui.system.sec_facts")} wide
      info={t("ui.system.sec_facts_info", {
        days: facts.overdue_days, percent: formatNumber(facts.overdue_warn_share * 100, 0),
      })}>
      <Dot ok={!facts.overdue_warning} />
      {parts.join(" · ")}
      <span className="text-muted-foreground">
        {" · "}
        {facts.latest_read
          ? t("ui.system.sec_facts_latest", { time: formatEt(facts.latest_read) })
          : t("ui.system.sec_facts_never")}
      </span>
    </Row>
  );
}

const GRID = "grid grid-cols-[repeat(auto-fill,minmax(min(13rem,100%),1fr))] gap-x-6 gap-y-2.5 text-table";
// The rows' labels in the outline drawn while the state is read (the SEC facts' row is wide).
const OUTLINE = ["ui.system.worker", "ui.sec_contact.title", "ui.system.sec_facts",
  "ui.system.free_disk", "ui.system.database", "ui.system.filings", "ui.system.latest_backup",
  "ui.system.job_retention", "ui.system.migration", "ui.system.version", "ui.system.scope"];

/**
 * Local service, storage and backup state; read only. While
 * it is read, the rows' labels with a moving outline for each value, at least as tall as the
 * rows were last time, so the sections under it stay where they are when it comes.
 */
export function SystemStatus() {
  const { t } = useTranslation(["data", "settings", "translation"]);
  const query = useQuery({
    queryKey: ["system"],
    queryFn: () => unwrap(client.GET("/api/v1/system")),
    refetchInterval: (state) => systemRefreshInterval(state.state.data?.storage.inventory_status),
  });
  const data = query.data;
  const storage = data?.storage;
  const latestBackup = storage?.backup_list[0];
  const [box, kept] = useKeptHeight<HTMLDListElement>("data-system");
  return (
    <Card title={t("ui.system.title")} info={t("ui.system.description")}>
      {query.error && <ErrorState compact error={query.error} retry={() => void query.refetch()} retrying={query.isFetching} />}
      {!data || !storage ? (query.error ? null
        : <dl data-system-loading aria-busy className={GRID}
          style={kept ? { minHeight: kept } : undefined}>
          {OUTLINE.map((key) => <Row key={key} label={t(key)} wide={key === "ui.system.sec_facts" || key === "ui.system.scope"}>
            <Skeleton className="h-5 w-3/4" /></Row>)}
        </dl>
      ) : (
        <dl ref={box} className={GRID}>
          <Row label={t("ui.system.worker")}>
            <Dot ok={data.worker.online} />
            {data.worker.online === null
              ? tm(data.worker.error) || t("ui.system.unknown")
              : data.worker.online ? t("ui.system.online") : t("ui.system.offline")}
            {data.worker.last_seen && <span className="text-muted-foreground"> · {formatEt(data.worker.last_seen)}</span>}
          </Row>
          {/* Without a contact the cell holds a sentence on how to add one. */}
          <Row label={t("ui.sec_contact.title")} wide={!data.sec_user_agent.configured}>
            <Dot ok={data.sec_user_agent.configured} />
            {data.sec_user_agent.configured
              ? t(data.sec_user_agent.source === "config_file" ? "ui.sec_contact.status.config_file" : "ui.system.configured")
              : tm(data.sec_user_agent.message)}
          </Row>
          {data.sec_facts && <SecFacts facts={data.sec_facts} />}
          <Row label={t("ui.system.free_disk")}>
            {typeof storage.free_bytes === "number" ? `${formatNumber(storage.free_bytes / GIB, 1)} GiB` : t("ui.system.unknown")}
          </Row>
          <Row label={t("ui.system.database")}>
            {typeof storage.database === "number" ? `${formatNumber(storage.database / MIB, 0)} MiB` : t("ui.system.unknown")}
          </Row>
          <Row label={t("ui.system.filings")}>
            {storage.inventory_status === "fresh"
              ? t("ui.system.filings_value", { count: storage.objects ?? 0, size: formatNumber((storage.bytes ?? 0) / MIB, 0) })
              : t(`ui.system.inventory.${storage.inventory_status ?? "stale"}`, { defaultValue: t("ui.system.unknown") })}
          </Row>
          <Row label={t("ui.system.latest_backup")}>
            {latestBackup?.completed_at ? (
              <>
                {formatEt(latestBackup.completed_at)}
                <span className="text-muted-foreground">
                  {" · "}
                  {latestBackup.restore_verified_at ? t("ui.system.restore_verified") : t("ui.system.restore_unverified")}
                </span>
              </>
            ) : t("ui.system.no_backup")}
          </Row>
          <Row label={t("ui.system.job_retention")} info={t("ui.system.job_retention_info")}>
            {data.job_retention
              ? t("ui.system.job_retention_value", {
                  count: formatNumber(data.job_retention.deleted, 0),
                  time: formatEt(data.job_retention.ran_at),
                })
              : t("ui.system.job_retention_none")}
          </Row>
          <Row label={t("ui.system.migration")}><Heads migration={data.migration} /></Row>
          <Row label={t("ui.system.version")}>{data.version}</Row>
          <Row label={t("ui.system.scope")} wide>{tm(data.automatic_collection_scope)}</Row>
        </dl>
      )}
    </Card>
  );
}
