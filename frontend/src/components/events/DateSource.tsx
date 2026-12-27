import { useTranslation } from "react-i18next";
import { type EventItem, sessionLabel } from "@/lib/events";
import { cn } from "@/lib/utils";
import { InfoTip } from "@/components/ui/info";
import { Tag } from "@/components/ui/tag";
import { EarningsDates } from "@/components/events/EarningsDates";

/** Whether a date still has no 8-K on this computer to compare it with. */
export const uncompared = (event: Pick<EventItem, "date_check">) =>
  ["unchecked", "missing"].includes(event.date_check?.status ?? "");

/** Local comparison only; fetching 8-K records requires the explicit button. */
export function DateSource({ event, verify = false, since, onChecked }: {
  event: Pick<EventItem, "ticker" | "date_source" | "date_check">; verify?: boolean; since?: string; onChecked?: () => void;
}) {
  const { t } = useTranslation();
  const check = event.date_check;
  if (!event.date_source) return null;
  const code = check?.status === "review" && check.reasons.length ? `review_${check.reasons.join("_")}` : check?.status;
  return (
    <div className="flex flex-wrap items-center gap-x-1.5 gap-y-1 text-caption" data-testid="event-date-source">
      <Tag>{t(`ui.events.dates.provider.${event.date_source}`)}</Tag>
      {check && (
        <span className={cn("inline-flex items-center gap-1", check.status === "review" ? "text-doubt" : "text-muted-foreground")}>
          {t(`ui.events.dates.check.${code}`)}
          {check.sec_date && (
            <InfoTip>
              <span>{t("ui.events.dates.sec_value", { date: check.sec_date, session: sessionLabel(check.sec_session ?? "unknown"), time: check.sec_announced_at?.slice(11, 16) ?? "" })}</span>
              {check.sec_url && <a href={check.sec_url} target="_blank" rel="noreferrer" className="ml-1 underline">{t("ui.events.dates.provider.sec")}</a>}
            </InfoTip>
          )}
        </span>
      )}
      {verify && uncompared(event) && <EarningsDates verifySymbol={event.ticker} verifySince={since} onChecked={onChecked} />}
    </div>
  );
}
