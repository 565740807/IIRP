import { useTranslation } from "react-i18next";
import type { Schemas } from "@/lib/api-client";
import { formatDay, formatMoney, formatPrice } from "@/lib/format";
import { readableCase, side } from "@/lib/insider";
import { Tag } from "@/components/ui/tag";

export type Trade = Schemas["InsiderTransaction"];

/** A filing that names no currency is in US dollars; only another currency is shown. */
export function money(value: unknown, currency: string | null | undefined, signed = false, language?: string, trimZeros = false) {
  return formatMoney(value, { signed, trimZeros, currency: currency && currency !== "USD" ? currency : undefined, language });
}

export function price(value: unknown, currency: string | null | undefined, language?: string) {
  return formatPrice(value, currency && currency !== "USD" ? currency : undefined, language);
}

export function signedAmount(row: Trade) {
  const direction = side(row);
  if (row.amount == null) return null;
  return direction === "sell" ? -Number(row.amount) : Number(row.amount);
}

export function plan(flag: string | null | undefined) {
  const value = (flag ?? "").trim().toLowerCase();
  return ["1", "true", "yes"].includes(value) ? "yes" : ["0", "false", "no"].includes(value) ? "no" : null;
}

/** A trade dated after its own filing: kept as filed, marked, left out of the windows. */
export function DateAnomaly({ row, className }: { row: Trade; className?: string }) {
  const { t } = useTranslation();
  if (!row.date_anomaly) return null;
  return <Tag tone="warn" className={className} title={t("ui.feed.date_anomaly_detail", {
    trade: formatDay(row.date_anomaly.transaction_date), accepted: formatDay(row.date_anomaly.accepted_date),
  })}>{t("ui.feed.date_anomaly")}</Tag>;
}

/** A company page's row or filing that a predecessor issuer filed before it was replaced. */
export function PredecessorMark({ name, cik }: { name?: string | null; cik?: string | null }) {
  const { t } = useTranslation();
  return <Tag data-predecessor title={t("ui.trades.predecessor_tip", { name: readableCase(name ?? cik ?? ""), cik: Number(cik) || cik })}>
    <span>{t("ui.trades.predecessor")}</span></Tag>;
}
