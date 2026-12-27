import { useEffect, useRef, useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { CheckCircle2, LoaderCircle, TriangleAlert } from "lucide-react";
import { client, unwrap } from "@/lib/api-client";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Field } from "@/components/ui/field";
import { useSecContactDescription } from "./SecContact";
import { Input } from "@/components/ui/input";

function useSecContact() {
  return useQuery({ queryKey: ["sec-contact"], queryFn: () => unwrap(client.GET("/api/v1/sec-contact")) });
}

/** Name and e-mail for the SEC User-Agent, saved in the local database; read-only when deploy/.env sets it. */
export function SecContactDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const contact = useSecContact();
  const description = useSecContactDescription();
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const save = useMutation({
    mutationFn: () => unwrap(client.PUT("/api/v1/sec-contact", { body: { name, email } })),
    onSuccess: (data) => {
      queryClient.setQueryData(["sec-contact"], data);
      for (const key of ["collection-policy", "system", "system-health", "freshness"])
        void queryClient.invalidateQueries({ queryKey: [key] });
    },
  });
  const { reset } = save;
  const data = contact.data;
  // Fill the form each time the dialog opens; a save that updates the contact keeps its confirmation.
  const saved = useRef(data);
  saved.current = data;
  useEffect(() => {
    if (!open) return;
    reset();
    setName(saved.current?.name ?? "");
    setEmail(saved.current?.email ?? "");
  }, [open, reset]);
  // Opened before the contact was read: fill in what the reader has not typed yet.
  const read = !!data;
  useEffect(() => {
    if (!read) return;
    setName((value) => value || (saved.current?.name ?? ""));
    setEmail((value) => value || (saved.current?.email ?? ""));
  }, [read]);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    save.mutate();
  };
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{t("ui.sec_contact.title")}</DialogTitle>
          <DialogDescription>{description}</DialogDescription>
        </DialogHeader>
        {data && !data.editable ? (
          <p className="flex gap-2 rounded-control bg-muted px-3 py-2 text-table">
            {data.configured ? <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-ok" /> : <TriangleAlert className="mt-0.5 size-4 shrink-0 text-warn" />}
            <span>{data.configured ? t("ui.sec_contact.from_config") : t("ui.sec_contact.banner_config")}</span>
          </p>
        ) : (
          <form onSubmit={submit} className="space-y-3 text-body">
            {contact.error && !data && <p role="alert" className="text-caption text-destructive">{contact.error.message}</p>}
            <Field stack name={t("ui.sec_contact.name")}>
              <Input value={name} onChange={(event) => setName(event.target.value)} autoComplete="name" maxLength={80} required className="w-full" />
            </Field>
            <Field stack name={t("ui.sec_contact.email")}>
              <Input type="email" value={email} onChange={(event) => setEmail(event.target.value)} autoComplete="email" maxLength={254} required className="w-full" />
            </Field>
            {(name.trim() || email.trim()) && (
              <p className="text-caption text-muted-foreground">
                {t("ui.sec_contact.preview")}: <code className="rounded-sm bg-muted px-1 py-0.5 break-all">{`${name.trim().replace(/\s+/g, " ")} ${email.trim()}`}</code>
              </p>
            )}
            {save.error && <p role="alert" className="text-destructive">{save.error.message}</p>}
            {save.isSuccess && (
              <p role="status" className="flex items-center gap-1.5 text-ok">
                <CheckCircle2 className="size-4" />
                {t("ui.sec_contact.saved")}
              </p>
            )}
            <div className="flex justify-end">
              <Button type="submit" size="control" disabled={save.isPending || !name.trim() || !email.trim()}>
                {save.isPending && <LoaderCircle className="motion-safe:animate-spin" />}
                {t("ui.sec_contact.save")}
              </Button>
            </div>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}

