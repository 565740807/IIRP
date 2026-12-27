import { primarySummary } from "./insider";
import type { FeedGroup } from "./feedStream";

type Trader = FeedGroup["trader_groups"][number];

/**
 * One line of the latest filings: what one filer (or joint filers) did in one way on one day, out
 * of a company's filings of a day. ``more``: the last line of a group the server did not send in
 * full; the company's page has the rest.
 */
export type FeedRow = {
  id: string; group: FeedGroup; trader: Trader;
  main: Trader["summary"][number] | undefined; others: Trader["summary"];
  /** The key of its prices in the feed's price read. */
  priceKey: string;
  /** Set when the trade is dated after its filing: it has no window. */
  anomaly: { transaction_date: string; accepted_date: string } | undefined;
  more: boolean;
};

export function feedRows(groups: readonly FeedGroup[]): FeedRow[] {
  return groups.flatMap((group) => {
    const anomalies = new Map(group.transactions.flatMap((row) => row.date_anomaly && row.transaction_date
      ? [[row.transaction_date, row.date_anomaly as FeedRow["anomaly"]] as const] : []));
    return group.trader_groups.map((trader, index): FeedRow => {
      const main = primarySummary(trader.summary);
      return {
        id: `${group.id}:${trader.id}`, group, trader, main,
        others: trader.summary.filter((summary) => summary !== main),
        priceKey: `${group.revision_id}:${trader.id}`,
        anomaly: trader.transaction_date ? anomalies.get(trader.transaction_date) : undefined,
        more: !!group.next_trader_cursor && index === group.trader_groups.length - 1,
      };
    });
  });
}

const same = (a: readonly string[], b: readonly string[]) =>
  a.length === b.length && [...a].sort().join() === [...b].sort().join();

/**
 * The transactions a line stands for, out of those its group came with; null when some are not
 * there (a group carries its first twenty) or cannot be told apart, so they have to be read.
 */
export function rowTrades({ group, trader }: FeedRow) {
  const owners = trader.owners.map((owner) => owner.id);
  const rows = group.transactions.filter((row) => row.transaction_date === trader.transaction_date
    && same(row.owner_ids ?? [], owners)
    && trader.summary.some((summary) => summary.table === row.table && summary.code === row.code
      && (summary.currency ?? null) === (row.currency ?? null)));
  return rows.length === trader.rows ? rows : null;
}

