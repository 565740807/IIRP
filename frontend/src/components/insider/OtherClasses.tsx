import { useTranslation } from "react-i18next";

/**
 * "Also LEN-B" beside a company's code: the other share classes its filings list. The page
 * reads the selected primary code; the others are named, not read.
 */
export function OtherClasses({ ticker, others }:
  { ticker: string; others?: readonly string[] | null }) {
  const { t } = useTranslation();
  if (!others?.length) return null;
  return (
    <span data-other-classes title={t("ui.entity.stock.other_classes_tip", { ticker })}
      className={"self-center text-xs font-normal whitespace-nowrap text-muted-foreground"
        + " tabular-nums"}>
      {t("ui.entity.stock.other_classes", { codes: others.join(", ") })}
    </span>
  );
}
