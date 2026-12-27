import { useMemo, type ReactNode } from "react";
import type { UseQueryResult } from "@tanstack/react-query";
import { useLocation, useNavigate } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { formatCompact, formatDay, formatPrice } from "@/lib/format";
import { readableCase, rolesText } from "@/lib/insider";
import { sourceContext } from "@/lib/navigation";
import { Card } from "@/components/ui/card";
import { DataList, type ListColumn } from "@/components/ui/data-list";
import { ReadState } from "@/components/ui/read-state";
import { Tag } from "@/components/ui/tag";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { TradeSide } from "@/components/ui/trade-side";
import { SplitMark } from "@/components/insider/SplitMark";
import { PredecessorMark } from "@/components/insider/tradeText";
import { Amount, emptyText, type Summary } from "./InsiderSummary";

type Filing = Summary["filings"][number];

/** "10/27", or the first and last day of a filing that spans several: "10/24–10/28". */
function days(filing: Filing) {
  const end = formatDay(filing.end_date, { numeric: true, recent: true });
  return filing.start_date === filing.end_date ? end
    : `${formatDay(filing.start_date, { numeric: true, recent: true })}–${end}`;
}

/** A line for each side of a filing that both buys and sells. */
const sides = (filing: Filing, cell: (side: Filing["sides"][number]) => ReactNode) =>
  filing.sides.map((side) => <div key={side.side}>{cell(side)}</div>);

/**
 * The ten latest filings of open-market purchases and sales, a line each: days, first filer (with
 * the count of joint filers) and role, then each side with the 10b5-1 mark, shares, average price
 * and amount; the server merges and sums the trades. A line opens its first trade. "All N →" opens
 * the insiders' own topic over the same six months, N being the server's count.
 */
export function RecentTrades({ read, status, updating, all }: {
  read: UseQueryResult<Summary, Error>;
  status: string | null | undefined;
  updating: boolean;
  /** The address of all of them. */
  all: string;
}) {
  const { t } = useTranslation();
  const location = useLocation();
  const navigate = useNavigate();
  const columns = useMemo((): ListColumn<Filing>[] => [
    { id: "days", head: t("ui.trades.traded"), min: 60, grow: 0.4, link: true, cell: (filing) => <>
      {days(filing)}
      {filing.predecessor && <> <PredecessorMark name={filing.issuer_name} cik={filing.issuer_id} /></>}
      <SplitMark note={filing.sides.find((side) => side.split)?.split} />
    </> },
    { id: "person", head: t("ui.entity.overview.person"), min: 120, grow: 2, priority: 0, cell: (filing) => {
      const names = filing.owners.map((owner) => readableCase(owner.name));
      const roles = filing.owners[0] ? rolesText(filing.owners[0]) : "";
      return (
        <span data-filer title={[names[0], roles].filter(Boolean).join(" · ")}>
          {names[0]}
          {names.length > 1 && <>{" "}<Tooltip>
            <TooltipTrigger data-joint aria-label={names.join(", ")}
              className="touch-hit text-muted-foreground [--touch-hit-x:14px] [--touch-hit-y:11px]">+{names.length - 1}</TooltipTrigger>
            <TooltipContent>{names.join(", ")}</TooltipContent>
          </Tooltip></>}
          {roles && <span className="text-caption text-muted-foreground"> {roles}</span>}
        </span>
      );
    } },
    { id: "shares", head: t("ui.trades.shares"), min: 64, grow: 0, numeric: true, priority: 2,
      cell: (filing) => sides(filing, (side) => formatCompact(side.shares)) },
    { id: "average", head: t("ui.entity.overview.average"), min: 72, grow: 0, numeric: true, priority: 3,
      cell: (filing) => sides(filing, (side) => formatPrice(side.average)) },
    { id: "side", head: t("ui.trades.action"), min: 112, grow: 0.5, priority: 0,
      cell: (filing) => sides(filing, (side) => <span className="flex min-w-0 items-center gap-1.5">
        <TradeSide side={side.side as "buy" | "sell"}>{t(`ui.entity.legend.${side.side}`)}</TradeSide>
        {side.plan && <Tag title={t("ui.trades.plan_tip")}>{t("ui.trades.plan")}</Tag>}</span>) },
    { id: "amount", head: t("ui.entity.overview.total"), min: 64, grow: 0, numeric: true, priority: 0,
      cell: (filing) => sides(filing, (side) => <span className="font-semibold"
        title={`${t("ui.entity.overview.average")} ${formatPrice(side.average)}`}>
        <Amount amount={side.amount} estimated={side.estimated} missing={side.missing_price_rows} /></span>) },
  ], [t]);
  const total = read.data?.trades;
  const href = (filing: Filing) => `/transactions/${filing.transaction_id}`;
  return (
    <Card id="insider" scroll title={t("ui.entity.overview.recent")} updating={updating}
      more={{ to: all, state: location.state, label: total === undefined ? t("ui.entity.overview.all")
        : t("ui.entity.overview.recent_all", { count: total }) }}>
      <ReadState read={read} skeleton="list" fill
        pending={!!read.data && !read.data.filings.length && status === undefined}
        empty={(data) => !data.filings.length && { title: t(emptyText(status)) }}>
        {(data) => (
          <DataList label={t("ui.entity.overview.recent")} rows={data.filings} columns={columns} dense
            rowId={(filing) => filing.accession} height="fill" href={href} linkState={sourceContext(location)}
            onOpen={(filing) => void navigate(href(filing), { state: sourceContext(location) })} />
        )}
      </ReadState>
    </Card>
  );
}
