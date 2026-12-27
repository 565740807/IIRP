import { useTranslation } from "react-i18next";
import { useDisplaySettings, useFontChoice, useThemeChoice } from "@/lib/display";
import { FONTS } from "@/lib/font";
import { THEMES } from "@/lib/theme";
import { Card } from "@/components/ui/card";
import { RadioGroup } from "@/components/ui/radio-group";
import { Segmented } from "@/components/ui/segmented";
import { SaveState } from "./SaveState";

/** Light, dark or as the system: the same switch in the settings and in the top bar's menu. */
export function ThemeSwitch({ choice, fill }: { choice: ReturnType<typeof useThemeChoice>; fill?: boolean }) {
  const { t } = useTranslation();
  return <Segmented label={t("ui.settings.theme.title")} value={choice.theme} onValue={choice.choose} fill={fill}
    className={fill ? undefined : "self-start"}
    options={THEMES.map((theme) => ({ value: theme, label: t(`ui.settings.theme.${theme}`) }))} />;
}

function FontChoice({ choice }: { choice: ReturnType<typeof useFontChoice> }) {
  const { t } = useTranslation();
  return (
    <div className="mt-3 border-t pt-3" data-font-settings>
      <h3 className="text-table font-semibold">{t("ui.settings.font.title")}</h3>
      <RadioGroup name="display-font" label={t("ui.settings.font.title")} value={choice.font} onValue={choice.choose}
        options={FONTS.map((font) => ({ value: font, label: t(`ui.settings.font.${font}`) }))} />
      <p className="mt-1 text-caption text-muted-foreground">{t("ui.settings.font.hint")}</p>
      {choice.save.error && <p role="alert" className="mt-1 text-caption text-destructive">{choice.save.error.message}</p>}
    </div>
  );
}

type Save = { isPending: boolean; isSuccess: boolean; submittedAt: number };
/** Beside the title, for both: the one being saved, else the one saved last. */
function lastSave(...saves: Save[]) {
  return saves.reduce((last, save) => save.submittedAt > last.submittedAt ? save : last);
}

export function Appearance() {
  const { t } = useTranslation();
  useDisplaySettings();
  const choice = useThemeChoice();
  const font = useFontChoice();
  return (
    <Card id="theme-settings" title={t("ui.settings.theme.title")} actions={<SaveState save={lastSave(choice.save, font.save)} />}>
      <ThemeSwitch choice={choice} />
      <p className="mt-2 text-caption text-muted-foreground">{t("ui.settings.theme.hint")}</p>
      {choice.save.error && <p role="alert" className="mt-1 text-caption text-destructive">{choice.save.error.message}</p>}
      <FontChoice choice={font} />
    </Card>
  );
}
