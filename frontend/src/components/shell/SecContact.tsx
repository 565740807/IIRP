import { lazy, Suspense, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Mail } from "lucide-react";
import { client, unwrap } from "@/lib/api-client";
import { SEC_CONTACT_NOTES } from "@/features";
import { useGuest } from "@/lib/access";
import { Button } from "@/components/ui/button";
import { PageLanguage } from "@/components/PageLanguage";
import { Notice } from "@/components/ui/notice";
import { BlockSkeleton } from "@/components/ui/states";

const ContactContent = lazy(() => import("./SecContactDialog").then(module => ({ default: module.SecContactDialog })));

/** The core sentence lives in settings. Feature sentences load with the application entry. */
export function useSecContactDescription() {
  const { t, i18n } = useTranslation(["settings", "translation"]);
  return [t("ui.sec_contact.description"), ...SEC_CONTACT_NOTES.map((key) => t(key))]
    .join(i18n.language === "zh" ? "" : " ");
}

/** The owner's SEC contact; a guest neither reads nor sees it. */
export function useSecContact() {
  const guest = useGuest();
  return useQuery({ queryKey: ["sec-contact"], queryFn: () => unwrap(client.GET("/api/v1/sec-contact")), enabled: !guest });
}

export function SecContactDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  return open ? <Suspense fallback={<BlockSkeleton height="h-64" className="fixed top-1/2 left-1/2 z-50 w-96 -translate-x-1/2 -translate-y-1/2" />}>
    <PageLanguage namespaces={["settings", "translation"]}><ContactContent open={open} onOpenChange={onOpenChange} /></PageLanguage>
  </Suspense> : null;
}

/** Home page notice while SEC has no usable contact; opens the dialog. */
export function SecContactBanner() {
  const { t } = useTranslation();
  const contact = useSecContact();
  const [open, setOpen] = useState(false);
  const data = contact.data;
  return (
    <>
      {data && !data.configured && (
        <Notice title={<Mail className="size-4 text-warn" aria-hidden />} action={data.editable && (
          <Button size="control" onClick={() => setOpen(true)}>{t("ui.sec_contact.add")}</Button>
        )}>
          {data.editable ? t("ui.sec_contact.banner") : t("ui.sec_contact.banner_config")}
        </Notice>
      )}
      <SecContactDialog open={open} onOpenChange={setOpen} />
    </>
  );
}
