import { useMemo } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { useLink } from "@/lib/link";
import { useTranslation } from "react-i18next";
import { formatAccepted, formatDay, formatLocal, formatNumber, formatSignedRatio } from "@/lib/format";
import { actionLabel, filedTicker, leadOwner, readableCase, rolesText, side } from "@/lib/insider";
import { sourceContext } from "@/lib/navigation";
import { sortNumber } from "@/lib/tableSort";
import { choiceFrom, withChoice } from "@/lib/urlChoice";
import { useInsiderN, type Windows } from "@/lib/windows";
import type { EntityHistoryRead } from "@/components/entity/useEntityHistory";
import { rowLink } from "@/components/insider/Filers";
import { RoutineHabit, RoutineMark, routineHabit } from "@/components/insider/RoutineMark";
import { SplitMark } from "@/components/insider/SplitMark";
import { DateAnomaly, money, plan, PredecessorMark, price, signedAmount, type Trade } from "@/components/insider/tradeText";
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

const SCOPES = ["focus", "all"] as const;
const DASH = <span className="text-muted-foreground">—</span>;

/** A trade with its price moves around the trade day, so the columns stay the same while prices come. */
type Row = Trade & { prices: ReturnType<Windows["ticker"]>; window: ReturnType<Windows["get"]> };

const signedShares = (row: Trade) => row.shares == null ? null
  : `${row.direction === "D" ? "−" : row.direction === "A" ? "+" : ""}${formatNumber(row.shares, 0)}`;

/** Every figure of a trade as filed, with the price before and after it; those that do not fit
 * wait in the column settings. `habit`: only a row with another one is marked. */
function useColumns(n: number, person: string, habit: string | undefined) {
  const { t } = useTranslation();
  const location = useLocation();
  return useMemo((): ListColumn<Row>[] => [
    { id: "traded", head: t("ui.trades.traded"), min: 64, grow: 0.2, asc: true, sort: (row) => row.transaction_date,
      cell: (row) => <span className="font-medium">{formatDay(row.transaction_date, { numeric: true, recent: true })}</span> },
    { id: "filed", head: t("ui.trades.filed"), min: 116, grow: 0, priority: 6, hidden: true, asc: true, sort: (row) => row.accepted_at,
      cell: (row) => <span className="text-muted-foreground tabular-nums" title={row.accepted_at_basis === "filing_date"
        ? t("ui.trades.filing_date_only") : t("ui.time.local", { time: formatLocal(row.accepted_at) })}>
        {formatAccepted(row.accepted_at, row.accepted_at_basis, { numeric: true })}</span> },
    { id: "company", head: t("ui.trades.company"), min: 190, grow: 2, priority: 0, stay: true, asc: true,
      sort: (row) => row.ticker ?? row.issuer_name, cell: (row) => {
        const { lead } = leadOwner(row.owners, person);
        const name = readableCase(row.issuer_name ?? row.issuer_id);
        const filed = filedTicker(row.ticker, row.issuer_ticker_raw);
        return <span className="flex min-w-0 items-baseline gap-1.5">
          <span className="shrink-0 font-semibold tabular-nums"
            title={filed ? t("ui.ticker.filed", { raw: filed }) : undefined}>{row.ticker ?? "—"}</span>
          <Link to={`/companies/${row.issuer_id}`} state={sourceContext(location)} title={name}
            className={`max-w-full min-w-0 truncate hover:underline ${rowLink}`}>{name}</Link>
          {lead && lead.roles.length > 0 && <span className="min-w-0 shrink-[3] truncate text-caption text-muted-foreground"
            title={rolesText(lead)}>{rolesText(lead)}</span>}
        </span>;
      } },
    { id: "action", head: t("ui.trades.action"), min: 170, grow: 1.2, priority: 0, asc: true,
      sort: (row) => `${row.table}${row.code}`, cell: (row) => <span className="flex min-w-0 items-center gap-1.5">
        <TradeSide side={side(row)} title={actionLabel(row, t)} className="min-w-20 [&>span:last-child]:truncate">{actionLabel(row, t)}</TradeSide>
        {/* Marks without room fall to a second line, out of sight; the trade at the side has them all. */}
        <span className="flex h-5 max-w-[calc(100%-5.5rem)] shrink-0 flex-wrap content-start items-center gap-x-1.5 gap-y-2 overflow-hidden">
          <DateAnomaly row={row} />
          {plan(row.raw_10b5_1_flag) === "yes" && <Tag data-plan-mark title={t("ui.trades.plan_tip")}>{t("ui.trades.plan")}</Tag>}
          <RoutineMark compact="always" pattern={row.pattern === habit ? null : row.pattern} />
          {row.predecessor && <PredecessorMark name={row.issuer_name} cik={row.issuer_id} />}
        </span>
      </span> },
    { id: "shares", head: t("ui.trades.shares"), min: 84, grow: 0.2, numeric: true, priority: 3,
      sort: (row) => sortNumber(row.shares), cell: (row) => signedShares(row) ?? DASH },
    { id: "price", head: t("ui.trades.price"), min: 84, grow: 0.2, numeric: true, priority: 4,
      sort: (row) => sortNumber(row.price), cell: (row) => row.price == null ? DASH
        : <>{price(row.price, row.currency)}<SplitMark note={row.split} currency={row.currency} /></> },
    { id: "amount", head: t("ui.trades.amount"), min: 84, grow: 0.2, numeric: true, priority: 0,
      sort: (row) => sortNumber(signedAmount(row)), cell: (row) => signedAmount(row) == null ? DASH
        : money(signedAmount(row), row.currency, side(row) !== null) },
    { id: "after", head: t("ui.trades.after"), min: 132, grow: 0.2, numeric: true, priority: 5, hidden: true,
      sort: (row) => sortNumber(row.shares_after), cell: (row) => <>{row.shares_after == null ? "—" : formatNumber(row.shares_after, 0)}
        <span className="ml-1.5 text-caption text-muted-foreground">{row.shares_before === "0" ? t("ui.trades.new_position")
          : row.holding_change != null && formatSignedRatio(row.holding_change)}</span></> },
    { id: "ownership", head: t("ui.trades.ownership"), min: 90, grow: 0.6, priority: 7, hidden: true, asc: true,
      sort: (row) => row.direct_or_indirect, cell: (row) => row.direct_or_indirect === "D" ? t("ui.trades.direct")
        : row.direct_or_indirect !== "I" ? DASH : row.nature_of_ownership
          ? t("ui.trades.indirect_by", { nature: row.nature_of_ownership }) : t("ui.trades.indirect") },
    { id: "plan", head: t("ui.trades.plan"), info: t("ui.trades.plan_tip"), min: 80, grow: 0, priority: 8, hidden: true, asc: true,
      sort: (row) => plan(row.raw_10b5_1_flag), cell: (row) => {
        const value = plan(row.raw_10b5_1_flag);
        return value ? t(`ui.trades.plan_${value}`) : DASH;
      } },
    ...(["before", "after"] as const).map((which): ListColumn<Row> => ({
      id: which === "after" ? "after_n" : which, min: 76, grow: 0.1, numeric: true, priority: which === "after" ? 1 : 2,
      head: t(`ui.window.${which}_head`, { n }), label: t(`ui.window.${which}_head_long`, { n }),
      sort: (row) => sortNumber(row.window?.[which]?.value),
      cell: (row) => <WindowCell compact n={n} side={which} ticker={row.prices} change={row.window?.[which]} /> })),
  ], [t, location, n, person, habit]);
}

/**
 * A person's trades of the range: the purchases and sales, or all of them (``?rows=``). A row
 * chosen is outlined on the chart and shown at the side; Enter opens its page. The year's habit
 * is written once above the rows.
 */
export function PersonTrades({ read, selected, onSelect, onOpen }: {
  read: EntityHistoryRead; selected: string | null; onSelect: (id: string) => void; onOpen: () => void;
}) {
  const { t } = useTranslation();
  const location = useLocation();
  const navigate = useNavigate();
  const [params, changeLink] = useLink();
  const { id, history, data, windows } = read;
  const scope = choiceFrom(params, "rows", SCOPES, "focus");
  const setScope = (next: string) => changeLink((previous) => withChoice(previous, "rows", next, "focus"),
    { replace: true, state: location.state });
  const habit = useMemo(() => routineHabit(read.rows), [read.rows]);
  const rows = useMemo(() => read.rows.map((row): Row => ({ ...row, prices: windows.ticker(row.ticker),
    window: windows.get({ ticker: row.ticker, date: row.date_anomaly ? null : row.transaction_date }) })), [read.rows, windows]);
  const key = useMemo(() => rows.filter((row) => side(row) !== null), [rows]);
  const { columns, settings } = useListColumns("insider.trades", useColumns(windows.n, id, habit?.pattern));
  const { n, defaultN } = useInsiderN();
  const page = (row: Trade) => `/transactions/${row.id}${n !== defaultN ? `?n=${n}` : ""}`;
  const count = (value: number) => <span className="font-normal text-muted-foreground tabular-nums">{value}</span>;
  return (
    <Card title={t("ui.trades.table_label")} note={habit && <RoutineHabit habit={habit} />} updating={history.isFetching && !!data}
      actions={rows.length > 0 && <>
        <Segmented label={t("ui.entity.rows_label")} value={scope} onValue={setScope} options={[
          { value: "focus", label: <>{t("ui.entity.rows.focus")} {count(key.length)}</>, title: t("ui.feed.filter_tip.focus") },
          { value: "all", label: <>{t("ui.entity.rows.all")} {count(rows.length)}</> }]} />
        {settings}
      </>}>
      <ReadState read={history} skeleton="list" empty={(answer) => !answer.items.length
        && { title: t(answer.status === "NOT_FETCHED" ? "ui.entity.empty_not_fetched" : "ui.entity.empty") }}>
        {() => <DataList label={t("ui.trades.table_label")} rows={scope === "all" ? rows : key} columns={columns}
          rowId={(row) => row.id} idPrefix="trade-" height="fit" selected={selected} onSelect={onSelect}
          href={page} linkState={sourceContext(location)} remember="person.trades"
          onOpen={(row, how) => how === "enter" ? navigate(page(row), { state: sourceContext(location) }) : onOpen()}
          empty={<EmptyState title={t("ui.entity.focus_empty")} reason={t("ui.entity.focus_empty_reason", { count: rows.length })}
            action={<Button variant="outline" size="control" onClick={() => setScope("all")}>{t("ui.entity.show_all", { count: rows.length })}</Button>} />}
          footer={data?.truncated && <p className="py-2 text-caption text-muted-foreground">
            {t("ui.entity.truncated", { count: read.rows.length })}</p>} />}
      </ReadState>
    </Card>
  );
}
