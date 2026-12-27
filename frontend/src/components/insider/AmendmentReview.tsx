import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { client, unwrap } from "@/lib/api-client";
import { formatDay, formatNumber } from "@/lib/format";
import { actionLabel, readableCase } from "@/lib/insider";
import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/field";
import { Textarea } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import type { Trade } from "./tradeText";

const ACTIONS = ["ADD", "REPLACE", "UNCHANGED", "REMOVE"] as const;

/**
 * An amended filing whose rows could not be matched to the original
 * automatically: the reader records what the amendment does to which row,
 * with the evidence. Both source observations stay saved.
 */
export function AmendmentReview({ relation, transaction }: { relation: { id: string; action: string; original_event_id?: string | null }; transaction: Trade }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [action, setAction] = useState<(typeof ACTIONS)[number]>("ADD");
  const [original, setOriginal] = useState(relation.original_event_id ?? "");
  const [evidence, setEvidence] = useState("");
  const candidates = useQuery({
    queryKey: ["amendment-candidates", transaction.issuer_id],
    queryFn: () => unwrap(client.GET("/api/v1/companies/{entity_id}", { params: { path: { entity_id: transaction.issuer_id }, query: { limit: 100 } } })),
    enabled: open && action !== "ADD",
  });
  const save = useMutation({
    mutationFn: () =>
      unwrap(client.POST("/api/v1/amendments/{relation_id}/resolve", {
        params: { path: { relation_id: relation.id }, query: { action, original_event_id: action === "ADD" ? "" : original, evidence } },
      })),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["transaction"] }),
  });
  if (!open) return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-table" data-amendment={relation.id}>
      <p className="min-w-0 flex-[1_1_16rem] text-muted-foreground">{t("ui.amendment.hint")}</p>
      <Button size="control" variant="outline" onClick={() => setOpen(true)}>{t("ui.amendment.open")}</Button>
    </div>
  );
  return (
    <form className="flex flex-col gap-3" data-amendment={relation.id}
      onSubmit={(event) => { event.preventDefault(); save.mutate(); }}>
      <p className="text-table text-muted-foreground">{t("ui.amendment.hint")}</p>
      <Field stack name={t("ui.amendment.action")}>
        <Select value={action} onValue={setAction}
          options={ACTIONS.map((value) => ({ value, label: t(`ui.amendment.choice.${value}`) }))} />
      </Field>
      {action !== "ADD" && <Field stack name={t("ui.amendment.original")} error={candidates.error?.message}>
        <Select required value={original} onValue={setOriginal} options={[
          { value: "", label: t("ui.amendment.original_pick") },
          ...(candidates.data?.items ?? []).filter((row) => row.id !== transaction.id).map((row) => ({
            value: row.id,
            label: [formatDay(row.transaction_date), readableCase(row.owners[0]?.name ?? ""), actionLabel(row, t),
              formatNumber(row.shares, 0)].join(" · "),
          })),
        ]} />
      </Field>}
      <Field stack name={t("ui.amendment.evidence")} error={save.error?.message}>
        <Textarea required rows={2} value={evidence} onChange={(event) => setEvidence(event.target.value)}
          placeholder={t("ui.amendment.evidence_hint")} />
      </Field>
      <div className="flex flex-wrap items-center gap-3">
        <Button type="submit" size="control" disabled={save.isPending}>{t("ui.amendment.save")}</Button>
        {save.isSuccess && <span role="status" className="text-table text-muted-foreground">{t("ui.amendment.saved")}</span>}
      </div>
    </form>
  );
}
