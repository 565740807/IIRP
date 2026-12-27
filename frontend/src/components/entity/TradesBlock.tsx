import { useMemo } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { useLink } from "@/lib/link";
import { useTranslation } from "react-i18next";
import { formatAccepted, formatDay, formatLocal, formatNumber, formatSignedRatio } from "@/lib/format";
import { actionLabel, readableCase, side, sideClass } from "@/lib/insider";
import { sourceContext } from "@/lib/navigation";
import { sortNumber } from "@/lib/tableSort";
import { choiceFrom, withChoice } from "@/lib/urlChoice";
import type { Windows } from "@/lib/windows";
import { Filers } from "@/components/insider/Filers";
import { RoutineMark } from "@/components/insider/RoutineMark";
import { SplitMark } from "@/components/insider/SplitMark";
import {
  DateAnomaly, money, plan, PredecessorMark, price, signedAmount, type Trade,
} from "@/components/insider/tradeText";
import { WindowCell } from "@/components/insider/WindowCell";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { DataList, type ListColumn } from "@/components/ui/data-list";
import { useListColumns } from "@/components/ui/list-columns";
import { ReadState } from "@/components/ui/read-state";
import { Segmented } from "@/components/ui/segmented";
import { EmptyState } from "@/components/ui/states";
import { Tag } from "@/components/ui/tag";
import { TradeSide } from "@/components/ui/trade-side";
import type { EntityHistoryRead } from "./useEntityHistory";

const SCOPES = ["focus", "all"] as const;
const DASH = <span className="text-muted-foreground">—</span>;

/** A trade with its price moves around the trade day, so the columns stay the same while prices come. */
type Row = Trade & { prices: ReturnType<Windows["ticker"]>; window: ReturnType<Windows["get"]> };

/**
 * Every figure of a trade as filed, with the price before and after it; those that do not fit wait
 * in the column settings and in the large view. The date opens the trade's page.
 */
function useColumns(n: number) {
  const { t } = useTranslation();
  const location = useLocation();
  return useMemo((): ListColumn<Row>[] => [
    { id: "traded", head: t("ui.trades.traded"), min: 66, grow: 0.4, asc: true, sort: (row) => row.transaction_date,
      cell: (row) => <>
        <Link to={`/transactions/${row.id}`} state={sourceContext(location)} title={t("ui.trades.open")}
          className="touch-hit font-medium hover:underline [--touch-hit-y:11px]">{formatDay(row.transaction_date, { numeric: true, recent: true })}</Link>
        <SplitMark note={row.split} currency={row.currency} />
        {row.date_anomaly && <> <DateAnomaly row={row} /></>}
        {row.predecessor && <> <PredecessorMark name={row.issuer_name} cik={row.issuer_id} /></>}
      </> },
    { id: "filed", head: t("ui.trades.filed"), min: 116, grow: 0, hidden: true, asc: true, sort: (row) => row.accepted_at,
      cell: (row) => <span className="text-muted-foreground tabular-nums" title={row.accepted_at_basis === "filing_date"
        ? t("ui.trades.filing_date_only") : t("ui.time.local", { time: formatLocal(row.accepted_at) })}>
        {formatAccepted(row.accepted_at, row.accepted_at_basis, { numeric: true })}</span> },
    { id: "insider", head: t("ui.entity.overview.person"), min: 104, grow: 2, priority: 0, stay: true, asc: true,
      sort: (row) => row.owners.map((owner) => owner.name).join(", "), cell: (row) => <Filers owners={row.owners} line /> },
    { id: "action", head: t("ui.trades.action"), min: 96, grow: 1.4, priority: 0, asc: true,
      sort: (row) => `${row.table}${row.code}`, cell: (row) => (
        // A purchase or sale on the market in a word; any other in SEC's words with its code.
        <span className="flex min-w-0 items-center gap-1.5" title={actionLabel(row, t)}>
          {side(row) ? <TradeSide side={side(row)}>{t(`ui.entity.legend.${side(row)}`)}</TradeSide>
            : <span className={`truncate font-medium ${sideClass(row)}`}>{actionLabel(row, t)}</span>}
          {plan(row.raw_10b5_1_flag) === "yes"
            && <Tag data-plan-mark className="shrink-0" title={t("ui.trades.plan_tip")}>{t("ui.trades.plan")}</Tag>}
          <RoutineMark pattern={row.pattern} />
        </span>) },
    { id: "shares", head: t("ui.trades.shares"), min: 70, grow: 0, numeric: true, priority: 2, sort: (row) => sortNumber(row.shares),
      cell: (row) => row.shares == null ? DASH
        : `${row.direction === "D" ? "−" : row.direction === "A" ? "+" : ""}${formatNumber(row.shares, 0)}` },
    { id: "price", head: t("ui.trades.price"), min: 70, grow: 0, numeric: true, priority: 2, sort: (row) => sortNumber(row.price),
      cell: (row) => row.price == null ? DASH : price(row.price, row.currency) },
    { id: "amount", head: t("ui.trades.amount"), min: 78, grow: 0, numeric: true, priority: 0,
      sort: (row) => sortNumber(signedAmount(row)), cell: (row) => signedAmount(row) == null ? DASH
        : <span className={sideClass(row)}>{money(signedAmount(row), row.currency, side(row) !== null)}</span> },
    { id: "after", head: t("ui.trades.after"), min: 120, grow: 0, numeric: true, hidden: true, sort: (row) => sortNumber(row.shares_after),
      cell: (row) => <>{row.shares_after == null ? "—" : formatNumber(row.shares_after, 0)}{" "}
        <span className="text-caption text-muted-foreground">{row.shares_before === "0" ? t("ui.trades.new_position")
          : row.holding_change != null && formatSignedRatio(row.holding_change)}</span></> },
    { id: "ownership", head: t("ui.trades.ownership"), min: 90, grow: 0.6, hidden: true, asc: true, sort: (row) => row.direct_or_indirect,
      cell: (row) => row.direct_or_indirect === "D" ? t("ui.trades.direct") : row.direct_or_indirect !== "I" ? DASH
        : row.nature_of_ownership ? t("ui.trades.indirect_by", { nature: row.nature_of_ownership }) : t("ui.trades.indirect") },
    { id: "plan", head: t("ui.trades.plan"), info: t("ui.trades.plan_tip"), min: 74, grow: 0, hidden: true, asc: true,
      sort: (row) => plan(row.raw_10b5_1_flag), cell: (row) => {
        const value = plan(row.raw_10b5_1_flag);
        return value ? t(`ui.trades.plan_${value}`) : DASH;
      } },
    ...(["before", "after"] as const).map((which): ListColumn<Row> => ({
      id: which === "after" ? "after_n" : which, min: 62, grow: 0, numeric: true, priority: 1,
      head: <span title={t(`ui.window.${which}_head_long`, { n })}>{t(`ui.window.${which}_head`, { n })}</span>,
      label: t(`ui.window.${which}_head_long`, { n }), sort: (row) => sortNumber(row.window?.[which]?.value),
      cell: (row) => <WindowCell n={n} side={which} ticker={row.prices} change={row.window?.[which]} /> })),
  ], [t, location, n]);
}

/**
 * The trades of the insiders' range under the chart: the purchases and sales, or all of them
 * (``?rows=``); only one insider's while one is chosen. A row chosen is outlined on the chart, and
 * a mark chosen there brings its row into view.
 */
export function TradesBlock({ read, person, onEveryone, selected, onSelect }: {
  read: EntityHistoryRead;
  person: string | null;
  onEveryone: () => void;
  selected: string | null;
  onSelect: (row: Trade) => void;
}) {
  const { t } = useTranslation();
  const location = useLocation();
  const navigate = useNavigate();
  const [params, changeLink] = useLink();
  const { history, data, windows } = read;
  const scope = choiceFrom(params, "rows", SCOPES, "focus");
  // The link names the tab too: without one its rows would be taken for an older link's.
  const setScope = (next: string) => changeLink((previous) =>
    withChoice(withChoice(previous, "rows", next, "focus"), "tab", "insider", "overview"),
  { replace: true, state: location.state });
  const rows = useMemo(() => read.rows.filter((row) => !person || row.owners.some((owner) => owner.id === person))
    .map((row): Row => ({ ...row, prices: windows.ticker(row.ticker),
      window: windows.get({ ticker: row.ticker, date: row.date_anomaly ? null : row.transaction_date }) })),
  [read.rows, person, windows]);
  const key = useMemo(() => rows.filter((row) => side(row) !== null), [rows]);
  const every = useColumns(windows.n);
  const { columns, settings } = useListColumns("insider.stock", every, true);
  const who = person && data?.people.find((one) => one.id === person)?.name;
  const count = (value: number) => <span className="tabular-nums">{value}</span>;
  const list = (shown: readonly ListColumn<Row>[]) => (
    <DataList label={t("ui.trades.table_label")} rows={scope === "all" ? rows : key} columns={shown}
      rowId={(row) => row.id} dense height="fill" selected={selected}
      onSelect={(id) => onSelect(rows.find((row) => row.id === id)!)}
      onOpen={(row, how) => { if (how === "enter") void navigate(`/transactions/${row.id}`, { state: sourceContext(location) }); }}
      empty={<EmptyState compact title={t("ui.entity.focus_empty")}
        reason={t("ui.entity.focus_empty_reason", { count: rows.length })}
        action={<Button variant="outline" onClick={() => setScope("all")}>{t("ui.entity.show_all", { count: rows.length })}</Button>} />}
      footer={data?.truncated && <p className="py-2 text-caption text-muted-foreground">
        {t("ui.entity.truncated", { count: read.rows.length })}</p>} />
  );
  return (
    // The large view has room for every column.
    <Card id="insider" scroll zoom={list(every)} title={t("ui.entity.insider.trades")} note={who && readableCase(who)}
      updating={history.isFetching && !!data} actions={<>
        {person && <Button variant="ghost" onClick={onEveryone}>{t("ui.entity.insider.everyone")}</Button>}
        <Segmented label={t("ui.entity.rows_label")} value={scope} onValue={setScope} options={[
          { value: "focus", label: <>{t("ui.entity.rows.focus")} {count(key.length)}</>, title: t("ui.feed.filter_tip.focus") },
          { value: "all", label: <>{t("ui.entity.rows.all")} {count(rows.length)}</> }]} />
        {settings}
      </>}>
      <ReadState read={history} skeleton="list" fill empty={(answer) => !answer.items.length
        && { title: t(answer.status === "NOT_FETCHED" ? "ui.entity.empty_not_fetched" : "ui.entity.empty") }}>
        {() => list(columns)}
      </ReadState>
    </Card>
  );
}
