import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { TriangleAlert } from "lucide-react";
import { tm } from "@/i18n";
import { client, unwrap } from "@/lib/api-client";
import { formatEt } from "@/lib/format";
import { SecContactDialog, useSecContact, useSecContactDescription } from "@/components/shell/SecContact";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Field } from "@/components/ui/field";
import { ReadState } from "@/components/ui/read-state";
import { Switch } from "@/components/ui/switch";

const KEYS = ["sec", "market", "backup", "maintenance"] as const;

/** The name and e-mail SEC asks for: whether they are there, and the window to change them. */
function Contact() {
  const { t } = useTranslation(["data", "settings", "translation"]);
  const contact = useSecContact();
  const description = useSecContactDescription();
  const [open, setOpen] = useState(false);
  const data = contact.data;
  if (!data) return null;
  const status = data.source !== "none" && !data.configured
    ? t("ui.sec_contact.status.invalid") : t(`ui.sec_contact.status.${data.source}`);
  return (
    <Field name={t("ui.sec_contact.title")} group note={description} className="border-t py-3">
      <Button size="control" variant="outline" data-sec-contact aria-label={`${t("ui.sec_contact.title")}: ${status}`}
        className={data.configured ? undefined : "text-warn"} onClick={() => setOpen(true)}>{status}</Button>
      <SecContactDialog open={open} onOpenChange={setOpen} />
    </Field>
  );
}

/** What is collected and kept by itself: SEC filings, home quotes, the backup and the cleanup. */
export function Automatic() {
  // SEC status labels are shared with dialogs; wait for them independently of
  // which namespaces happen to be requested by other API responses.
  const { t } = useTranslation(["data", "settings", "translation"]);
  const queryClient = useQueryClient();
  const policies = useQuery({ queryKey: ["collection-policy"], queryFn: () => unwrap(client.GET("/api/v1/collection-policy")) });
  const update = useMutation({
    mutationFn: (body: { key: (typeof KEYS)[number]; enabled: boolean }) =>
      unwrap(client.PATCH("/api/v1/collection-policy", { body })),
    onSuccess: (data) => queryClient.setQueryData(["collection-policy"], data),
  });
  return (
    <Card title={t("ui.data.automatic")}>
      <ReadState read={policies}>
        {(data) => <div className="-my-3 divide-y">
          {KEYS.map((key) => {
            const policy = data.items.find((item) => item.key === key);
            if (!policy) return null;
            return (
              <Field key={key} name={t(`ui.data.policy.${key}`)} className="py-3" data-policy={key}
                error={update.error && update.variables?.key === key ? update.error.message : undefined}
                note={<>
                  {t(`ui.data.policy_tip.${key}`)}
                  {policy.last_run_at && <> {t("ui.data.last_run", { time: formatEt(policy.last_run_at) })}</>}
                  {policy.blocked_reason && (
                    <span className="block text-warn">
                      <TriangleAlert className="mr-1 inline size-3.5 align-[-2px]" aria-hidden />{tm(policy.blocked_reason)}
                    </span>
                  )}
                </>}>
                <Switch checked={policy.enabled} disabled={update.isPending}
                  onChecked={(enabled) => update.mutate({ key, enabled })} />
              </Field>
            );
          })}
        </div>}
      </ReadState>
      <div className="mt-3"><Contact /></div>
    </Card>
  );
}
