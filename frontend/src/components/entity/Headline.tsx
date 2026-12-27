import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { tm } from "@/i18n";
import type { Schemas } from "@/lib/api-client";
import { formatCompact, formatDay, formatMoney } from "@/lib/format";
import type { PageKind, Range } from "@/lib/insiderPrefs";

type History = Schemas["EntityHistory"];

/** "Last 6 months: 4 insiders sold 277K shares, $92.12M in total; 1 bought …" */
export function Headline({ data, kind, range, className }: {
  data: History; kind: PageKind; range: Range; className?: string;
}) {
  const { t } = useTranslation();
  const scope =
    range.mode === "months"
      ? t("ui.entity.scope.months", { count: range.months })
      : range.mode === "count"
        ? t("ui.entity.scope.count", { count: data.total })
        : t("ui.entity.scope.dates", { start: formatDay(range.start, { year: true }), end: formatDay(range.end, { year: true }) });
  const parts = (["sell", "buy"] as const).flatMap((which) => {
    const total = data.headline.find((item) => item.side === which);
    if (!total) return [];
    const amount = total.known_amount == null ? null : formatMoney(total.known_amount, { trimZeros: true, currency: total.currencies === 1 && total.currency && total.currency !== "USD" ? total.currency : undefined });
    return [
      <span key={which} className={which === "buy" ? "text-up" : "text-down"}>
        {t(`ui.entity.headline.${which}_${kind}`, { count: total.owners, shares: formatCompact(total.shares), amount: amount ?? "—" })}
        {total.missing_price_rows > 0 && <span className="text-muted-foreground">{t("ui.entity.headline.partial", { count: total.missing_price_rows })}</span>}
        {total.message && <span className="text-muted-foreground">{tm(total.message)}</span>}
      </span>,
    ];
  });
  return (
    <p className={className} data-insider-headline>
      <span className="font-medium">{scope}</span>{" "}
      {parts.length ? (
        parts.reduce<ReactNode[]>((all, part, index) => (index ? [...all, <span key={`s${index}`}>{t("ui.entity.headline.separator")}</span>, part] : [part]), [])
      ) : (
        <span className="text-muted-foreground">{t("ui.entity.headline.none")}</span>
      )}
      <span className="text-muted-foreground">
        {" · "}
        {t("ui.entity.headline.rows", { count: data.total, filings: data.filings ?? 0 })}
      </span>
    </p>
  );
}
