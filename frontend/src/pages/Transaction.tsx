import { useLocation, useParams, type Location } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { readableCase, side } from "@/lib/insider";
import { sourceContext, sourcePage } from "@/lib/navigation";
import { pageKey } from "@/lib/pages";
import { Cell } from "@/components/layout/cells";
import { PageHead } from "@/components/layout/page-head";
import { StudyLayout } from "@/components/layout/study-layout";
import { Card } from "@/components/ui/card";
import { Conclusion } from "@/components/ui/conclusion";
import { FactList } from "@/components/ui/fact-list";
import { ReadState } from "@/components/ui/read-state";
import { RefreshError } from "@/components/ui/states";
import { TradeSide } from "@/components/ui/trade-side";
import { AmendmentReview } from "@/components/insider/AmendmentReview";
import { NControl } from "@/components/insider/NControl";
import { money } from "@/components/insider/tradeText";
import { TradeCompany, TradeOwners } from "@/components/insider/trade/TradeDetail";
import {
  Footnotes, SameFiling, tradeFacts, TradePrices, tradeSentence, TradeWindows, undecided,
} from "@/components/insider/trade/TradeParts";
import { useTrade, type ReadTrade, type TradeRecord } from "@/components/insider/trade/useTrade";

/**
 * The way back: the page the trade was opened from as it was left (its address and state), named
 * by the person or company it is about; opened on its own, the company.
 */
function wayBack(row: TradeRecord | undefined, location: Location, t: (key: string) => string) {
  const source = sourcePage(location.state);
  const company = row && (row.ticker ?? readableCase(row.issuer_name ?? row.issuer_id));
  if (!source) return { to: row ? `/companies/${row.issuer_id}` : "/insiders",
    label: company ?? t("ui.page.insiders"), state: row && sourceContext(location) };
  const person = row?.owners.find((owner) => source.pathname === `/people/${owner.id}`);
  const label = person ? readableCase(person.name)
    : row && source.pathname === `/companies/${row.issuer_id}` ? company
      : t(`ui.page.${pageKey(source.pathname)}`);
  return { to: source.to, label, state: source.state };
}

/** One trade; another trade opened from its page starts empty, with its own request for prices. */
export function TransactionPage() {
  const { id = "" } = useParams();
  return <TransactionDetail key={id} id={id} />;
}

function TransactionDetail({ id }: { id: string }) {
  const { t } = useTranslation();
  const location = useLocation();
  const trade = useTrade(id);
  const { query, row, n, context } = trade;
  const back = wayBack(row, location, t);
  if (!row || !context) return (
    <StudyLayout head={<PageHead back={back} title={t("ui.page.transaction")} />}>
      <Cell span={12} chart>
        <Card title={t("ui.detail.facts")}>
          <ReadState read={query} skeleton="chart" fill>{() => null}</ReadState>
        </Card>
      </Cell>
    </StudyLayout>
  );
  const read = trade as ReadTrade;
  const relations = undecided(row);
  return (
    <StudyLayout
      head={<PageHead back={back} title={<TradeCompany read={read} />} actions={<NControl today={context.today} />} />}
      notice={query.error && <p className="text-table"><RefreshError error={query.error} className="text-warn" /></p>}
      answer={<Conclusion id={id} figures={row.amount == null ? [] : [{
        key: "amount", label: side(row) ? <TradeSide side={side(row)} /> : t("ui.trades.amount"), value: money(row.amount, row.currency),
      }]}>{tradeSentence(row, t)}</Conclusion>}
    >
      <Cell span={8} chart>
        <Card title={context.ticker ? t("ui.detail.price_title", { ticker: context.ticker, n }) : t("ui.entity.chart_none")}
          note={context.ticker && t("ui.window.unit")} info={t("ui.detail.basis.note", { n })}>
          <TradePrices read={read} kind="candles" />
        </Card>
      </Cell>
      <Cell span={4}>
        <Card title={t(row.owners.length > 1 ? "ui.detail.owners_joint" : "ui.detail.owners", { count: row.owners.length })} className="flex-none!"><TradeOwners row={row} /></Card>
        <Card title={t("ui.detail.windows", { n })}><TradeWindows read={read} /></Card>
      </Cell>
      <Cell span={6} mid={12}>
        <Card title={t("ui.detail.facts")}><FactList facts={tradeFacts(read, t)} /></Card>
      </Cell>
      <Cell span={6} mid={12}>
        {relations.length > 0 && <Card title={t("ui.amendment.title")}>
          {relations.map((relation) => <AmendmentReview key={relation.id} relation={relation} transaction={row} />)}
        </Card>}
        {!!row.footnotes?.length && <Card title={t("ui.detail.footnotes")}><Footnotes row={row} /></Card>}
        {row.accepted_at && <Card title={t("ui.detail.same_filing.title")}><SameFiling row={row} /></Card>}
      </Cell>
    </StudyLayout>
  );
}
