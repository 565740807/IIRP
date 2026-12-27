import type { ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { readableCase, rolesText, side } from "@/lib/insider";
import { sourceContext } from "@/lib/navigation";
import { PersonActions } from "@/lib/personActions";
import { cn } from "@/lib/utils";
import { useInsiderN } from "@/lib/windows";
import { Button } from "@/components/ui/button";
import { reachStyle } from "@/components/ui/control";
import { FactList } from "@/components/ui/fact-list";
import { ReadState } from "@/components/ui/read-state";
import { Tag } from "@/components/ui/tag";
import { TradeSide } from "@/components/ui/trade-side";
import { AmendmentReview } from "@/components/insider/AmendmentReview";
import { money, type Trade } from "@/components/insider/tradeText";
import {
  Footnotes, SameFiling, tradeFacts, TradePrices, tradeSentence, TradeWindows, undecided,
} from "./TradeParts";
import { useTrade, type ReadTrade } from "./useTrade";

/** Everyone who filed the trade, each with a link to their page, their role and what a feature adds. */
export function TradeOwners({ row }: { row: Pick<Trade, "owners"> }) {
  const { t } = useTranslation();
  const location = useLocation();
  if (!row.owners.length) return <p className="text-muted-foreground">{t("ui.feed.owner_unknown")}</p>;
  return (
    <ul className="space-y-1" data-trade-owners>
      {row.owners.map((owner) => {
        const name = readableCase(owner.name);
        return (
          <li key={owner.id} className="flex min-w-0 items-start gap-2">
            <div className="min-w-0 flex-1">
              <Link to={`/people/${owner.id}`} state={sourceContext(location)}
                className="font-semibold underline-offset-2 hover:underline">{name}</Link>
              {owner.roles.length > 0 && <span className="block text-caption text-muted-foreground">
                {rolesText(owner)}</span>}
            </div>
            <PersonActions id={owner.id} name={name} />
          </li>
        );
      })}
    </ul>
  );
}

/** The company, its code and, while SEC's list does not have the code for it, that it is unconfirmed. */
export function TradeCompany({ read: { row, unconfirmed } }: { read: ReadTrade }) {
  const { t } = useTranslation();
  const location = useLocation();
  return (
    <span className="inline-flex min-w-0 flex-wrap items-baseline gap-x-2">
      <Link to={`/companies/${row.issuer_id}`} state={sourceContext(location)} className={cn("hover:underline", reachStyle)}>
        {readableCase(row.issuer_name ?? row.issuer_id)}
      </Link>
      {row.ticker && <span className="text-table font-normal text-muted-foreground tabular-nums">{row.ticker}</span>}
      {unconfirmed && <Tag title={t("ui.entity.pending_tip")}>{t("ui.entity.pending")}</Tag>}
    </span>
  );
}

function Part({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="flex flex-col gap-2">
      <h3 className="text-block font-semibold">{title}</h3>
      {children}
    </section>
  );
}

/**
 * One trade beside a list or in a side sheet: who, what and how much, the price around it, what
 * the filing states and, where they apply, its notes and an amendment to decide on.
 */
export function TradeDetail({ id }: { id: string }) {
  const { t } = useTranslation();
  const location = useLocation();
  const trade = useTrade(id);
  const { n, defaultN } = useInsiderN();
  return (
    <ReadState read={trade.query} skeleton="chart">
      {() => {
        const read = trade as ReadTrade;
        const { row } = read;
        const relations = undecided(row);
        return (
          <article className="flex flex-col gap-4 text-body" data-trade-detail={id}>
            <TradeOwners row={row} />
            <div>
              <p className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 font-semibold">
                <TradeSide side={side(row)} /><TradeCompany read={read} />
              </p>
              <p className="text-display font-semibold tracking-tight tabular-nums">
                {row.amount == null ? "—" : money(row.amount, row.currency)}</p>
              <p className="mt-1 text-table text-muted-foreground">{tradeSentence(row, t)}</p>
            </div>
            <TradePrices read={read} kind="line" />
            <TradeWindows read={read} />
            <FactList facts={tradeFacts(read, t)} />
            {!!row.footnotes?.length && <Part title={t("ui.detail.footnotes")}><Footnotes row={row} /></Part>}
            {relations.length > 0 && <Part title={t("ui.amendment.title")}>
              {relations.map((relation) => <AmendmentReview key={relation.id} relation={relation} transaction={row} />)}
            </Part>}
            <SameFiling row={row} />
            <div className="flex flex-wrap gap-2">
              <Button asChild size="control" className="flex-1">
                <Link to={`/companies/${row.issuer_id}`} state={sourceContext(location)}>
                  {t("ui.detail.open_company", { name: row.ticker ?? readableCase(row.issuer_name ?? row.issuer_id) })}</Link>
              </Button>
              <Button asChild size="control" variant="outline" className="flex-1">
                <Link to={`/transactions/${row.id}${n !== defaultN ? `?n=${n}` : ""}`} state={sourceContext(location)}>{t("ui.detail.open_page")}</Link>
              </Button>
            </div>
          </article>
        );
      }}
    </ReadState>
  );
}
