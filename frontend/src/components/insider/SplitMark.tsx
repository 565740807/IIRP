import { useTranslation } from "react-i18next";
import type { Schemas } from "@/lib/api-client";
import { formatDay, formatNumber, formatPrice } from "@/lib/format";
import { Tag } from "@/components/ui/tag";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

export type SplitNote = Schemas["SplitNote"];
type Translate = (key: string, options?: Record<string, unknown>) => string;

/** "8:1" for a split or reverse split, else the adjustment's ratio as saved. */
function ratio(event: SplitNote["events"][number]) {
  return event.new != null && event.old != null ? `${event.new}:${event.old}` : event.ratio;
}

function eventText(event: SplitNote["events"][number], t: Translate) {
  const kind = event.new == null || event.old == null ? "adjustment"
    : event.new >= event.old ? "split" : "reverse";
  return t(`ui.trades.split_event_${kind}`, { ratio: ratio(event), date: formatDay(event.date, { year: true }) });
}

/**
 * Why a trade's price and shares differ from its filing: the splits saved after its trade
 * day, and the filed shares and price when known. The server puts the row in today's shares
 * (``iirp.insider.splits``); this only words it.
 */
export function splitText(note: SplitNote, t: Translate, currency?: string | null) {
  const events = note.events.map((event) => eventText(event, t)).join(t("ui.trades.split_separator"));
  if (note.reported_shares == null && note.reported_price == null) {
    return t("ui.trades.split_tip_mixed", { events });
  }
  return t("ui.trades.split_tip", {
    events,
    shares: formatNumber(note.reported_shares, 0),
    price: formatPrice(note.reported_price, currency && currency !== "USD" ? currency : undefined),
  });
}

/** A small mark beside a price in today's shares, with the filed values on hover. */
export function SplitMark({ note, currency }: { note?: SplitNote | null; currency?: string | null }) {
  const { t } = useTranslation();
  if (!note) return null;
  const [first] = note.events;
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Tag data-split={note.factor} tabIndex={0} aria-label={splitText(note, t, currency)}
          className="ml-1 cursor-default px-1 leading-4">
          <span>{first && first.new != null ? ratio(first) : t("ui.trades.split_adjusted")}</span>
        </Tag>
      </TooltipTrigger>
      <TooltipContent className="max-w-xs">{splitText(note, t, currency)}</TooltipContent>
    </Tooltip>
  );
}
