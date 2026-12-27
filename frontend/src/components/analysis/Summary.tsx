import { useTranslation } from "react-i18next";
import type { SeasonalKind } from "@/lib/analysis";
import { useFold } from "@/lib/viewPrefs";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";

/** How the numbers are calculated; last on the page and folded. */
export function Method({ kind }: { kind: SeasonalKind }) {
  const { t } = useTranslation();
  const [open, setOpen] = useFold(`analysis.${kind}.method`, false);
  const items = [kind === "monthly" ? "candle_monthly" : "candle_interval", "change", "prices", "gap", "years", "up", "interval", "benchmark", "quartiles", "missing", "cache"];
  return (
    <Card id="a-method" title={t("ui.analysis.method.title")}
      actions={<Button size="control" variant="ghost" aria-expanded={open} onClick={() => setOpen(!open)}>
        {t(open ? "ui.view.less" : "ui.view.show_section")}</Button>}>
      {open && <ul className="max-w-5xl list-disc space-y-1 pl-5 text-body text-muted-foreground">
        {items.map((item) => <li key={item}>{t(`ui.analysis.method.${item}`)}</li>)}
      </ul>}
    </Card>
  );
}
