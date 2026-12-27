import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { LoaderCircle } from "lucide-react";
import { tm } from "@/i18n";
import { client, unwrap } from "@/lib/api-client";
import { formatLocal } from "@/lib/format";
import { SubjectPage } from "@/components/settings/SettingsPage";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Tag } from "@/components/ui/tag";

type Probe = "market_probe" | "sec_probe" | "fixture_check";
const PROBES: Probe[] = ["market_probe", "sec_probe", "fixture_check"];
const DONE = ["SUCCEEDED", "FAILED", "PARTIAL", "CANCELLED"];

/** Development probes (SAMPLE_ONLY): they never become coverage or research results. */
export function DiagnosticsPage() {
  const { t } = useTranslation();
  const [ticker, setTicker] = useState("AAPL");
  const start = useMutation({
    mutationFn: (kind: Probe) =>
      unwrap(client.POST("/api/v1/diagnostics/collections", { body: { kind, ticker } })),
  });
  const id = start.data?.job_id;
  const job = useQuery({
    queryKey: ["job", id],
    enabled: !!id,
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/jobs/{job_id}", { params: { path: { job_id: id! } }, signal })),
    refetchInterval: (state) => (state.state.data && DONE.includes(state.state.data.status) ? false : 1_500),
  });
  const current = job.data ?? start.data?.job;
  return (
    <SubjectPage subject="diagnostics">
      <Card title={t("ui.data.diagnostics")} note={t("ui.diagnostics.intro")}>
        <div className="grid min-w-0 gap-3">
          <Field name={t("ui.diagnostics.ticker")}>
            <Input value={ticker} onChange={(e) => setTicker(e.target.value.toUpperCase())} className="w-28 uppercase" />
          </Field>
          <div className="flex flex-wrap gap-2">
            {PROBES.map((kind) => (
              <Button key={kind} variant="outline" size="control" disabled={start.isPending} onClick={() => start.mutate(kind)}>
                {start.isPending && start.variables === kind && <LoaderCircle className="motion-safe:animate-spin" />}
                {t(`ui.diagnostics.${kind}`)}
              </Button>
            ))}
          </div>
          {start.error && <p role="alert" className="text-table text-destructive">{start.error.message}</p>}
          {current && (
            <div className="grid min-w-0 gap-1 border-t pt-2.5 text-table">
              <p className="flex flex-wrap items-center gap-2">
                <span className="font-medium">{tm(current.title)}</span>
                <Tag>{t(`ui.status.${current.status}`, { defaultValue: current.status })}</Tag>
                {!DONE.includes(current.status) && <LoaderCircle className="size-3.5 text-muted-foreground motion-safe:animate-spin" />}
                <span className="ml-auto text-caption text-muted-foreground">{formatLocal(String(current.updated_at))}</span>
              </p>
              {current.error && <p className="text-destructive">{tm(current.error)}</p>}
              {current.result && (
                <pre className="max-h-60 overflow-auto rounded-control bg-muted p-2.5 text-caption">{JSON.stringify(current.result, null, 2)}</pre>
              )}
            </div>
          )}
        </div>
      </Card>
    </SubjectPage>
  );
}
