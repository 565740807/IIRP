import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { client, unwrap, type Schemas } from "@/lib/api-client";
import { rowTrades, type FeedRow } from "@/lib/feedRows";
import { formatNumber } from "@/lib/format";
import { Chip } from "@/components/ui/chip";
import { ReadState } from "@/components/ui/read-state";
import { TradeDetail } from "./trade/TradeDetail";
import { price as money, type Trade } from "./tradeText";

type Row = Pick<Trade, "id" | "shares" | "price" | "currency">;

/** The trades of a line: with several, one button each, the first one shown. */
function Trades({ rows }: { rows: readonly Row[] }) {
  const { t } = useTranslation();
  const [chosen, choose] = useState(rows[0].id);
  return (
    <div className="flex flex-col gap-3">
      {rows.length > 1 && (
        <div role="group" aria-label={t("ui.latest.trades", { count: rows.length })} className="flex flex-col gap-2" data-line-trades>
          <p className="text-table text-muted-foreground">{t("ui.latest.trades", { count: rows.length })}</p>
          <div className="flex flex-wrap gap-1.5">
            {rows.map((row) => <Chip key={row.id} pressed={row.id === chosen} onClick={() => choose(row.id)}
              label={row.price == null ? formatNumber(row.shares, 0)
                : `${formatNumber(row.shares, 0)} @ ${money(row.price, row.currency)}`} />)}
          </div>
        </div>
      )}
      <TradeDetail key={chosen} id={chosen} />
    </div>
  );
}

/** A line of the latest filings in full: its trades, read when its group did not bring them all. */
export function FeedRowPreview({ row, session }: { row: FeedRow; session: string }) {
  const { t } = useTranslation();
  const own = rowTrades(row);
  const read = useQuery({
    queryKey: ["feed-line", session, row.id],
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/feed/groups/{group_id}", {
      params: { path: { group_id: row.group.id }, query: { session_id: session, trader_key: row.trader.id } }, signal })),
    enabled: !own,
  });
  if (own) return <Trades rows={own} />;
  return (
    <ReadState read={read} skeleton="chart" empty={(data) => !data.items.length && { title: t("ui.latest.gone") }}>
      {(data) => <Trades rows={data.items as Schemas["InsiderTransaction"][]} />}
    </ReadState>
  );
}
