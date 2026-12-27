import { useTranslation } from "react-i18next";
import { Check, LoaderCircle } from "lucide-react";

/** Beside a block that saves each change at once: that it is being saved, then that it is. */
export function SaveState({ save }: { save: { isPending: boolean; isSuccess: boolean } }) {
  const { t } = useTranslation();
  return (
    <span className="flex items-center gap-1 text-caption text-muted-foreground" role="status">
      {save.isPending ? <><LoaderCircle className="size-3 motion-safe:animate-spin" aria-hidden />{t("ui.settings.saving")}</>
        : save.isSuccess ? <><Check className="size-3 text-ok" aria-hidden />{t("ui.settings.saved")}</> : null}
    </span>
  );
}
