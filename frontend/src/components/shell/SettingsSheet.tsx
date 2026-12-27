import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useGuest } from "@/lib/access";
import { settingAnchor } from "@/lib/settings";
import { SettingsBlock, useSettingsSections } from "@/components/settings/sections";
import { Segmented } from "@/components/ui/segmented";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";

/** The reader's settings beside the page they are on: the same blocks as on the settings page. */
export function SettingsSheet({ open, setOpen, tab, setTab }: {
  open: boolean; setOpen: (open: boolean) => void; tab: string; setTab: (tab: string) => void;
}) {
  const { t } = useTranslation();
  const guest = useGuest();
  const sections = useSettingsSections();
  const shown = sections.find((section) => section.id === tab) ?? sections[0];
  const close = () => setOpen(false);
  return (
    <Sheet open={open} onOpenChange={setOpen}>
      <SheetContent width="600px" className="gap-0 bg-background">
        <SheetHeader>
          <SheetTitle>{t("ui.settings.title")}</SheetTitle>
          <SheetDescription>
            {t(guest ? "ui.guest.sandbox.settings_description" : "ui.settings.description")}
          </SheetDescription>
        </SheetHeader>
        {sections.length > 1 && (
          <div className="min-w-0 px-4 pb-3">
            <Segmented label={t("ui.settings.tabs_label")} value={shown.id} onValue={setTab}
              options={sections.map(({ id, label }) => ({ value: id, label: t(label) }))} />
          </div>
        )}
        <div key={shown.id} className="flex min-h-0 flex-1 flex-col gap-blocks overflow-y-auto px-4 pb-4" data-settings-shown={shown.id}>
          <SettingsBlock>{shown.render(close)}</SettingsBlock>
          {!guest && (
            <Link to={`/data#${settingAnchor(shown.id)}`} onClick={close}
              className="inline-flex min-h-control items-center self-start text-table text-muted-foreground hover:text-foreground">
              {t("ui.settings.all")} →
            </Link>
          )}
        </div>
      </SheetContent>
    </Sheet>
  );
}
