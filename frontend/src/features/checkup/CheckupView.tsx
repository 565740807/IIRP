import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";
import { EntityStudy } from "@/components/entity/EntityStudy";
import { Cell } from "@/components/layout/cells";
import { Card } from "@/components/ui/card";
import { Conclusion, ConclusionSkeleton } from "@/components/ui/conclusion";
import { ReadState } from "@/components/ui/read-state";
import { EmptyState } from "@/components/ui/states";
import { SignedValue } from "@/components/ui/signed-value";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tag } from "@/components/ui/tag";
import { formatDay, formatMoney, formatNumber } from "@/lib/format";
import { useCheckup, type Checkup, type CheckupItem } from "./api";
import { Quarters } from "./Quarters";

const day = (value: string | null | undefined) => formatDay(value, { year: true, numeric: true });
const percent = (value: number, digits = 1) => `${formatNumber(value * 100, digits)}%`;
const SMALL = "block text-caption font-normal text-muted-foreground";

/** An item's value in its own unit. */
function Value({ item }: { item: CheckupItem }) {
  const value = item.value;
  if (value == null) return "—";
  switch (item.key) {
    case "net_income": case "cash_flow": case "liquidity": return formatMoney(value);
    case "momentum": return <SignedValue value={value} as="ratio" />;
    // More of these is neither a rise nor a fall in the price.
    case "accruals": case "dilution": return <SignedValue value={value} as="ratio" plain />;
    case "volatility": return percent(value, 2);
    default: return percent(value);
  }
}

/** Where the value stands among the compared members, or why it is not ranked. */
function rank(t: TFunction, item: CheckupItem) {
  if (!item.compared || item.state !== "ok") return null;
  if (item.percentile == null) return <span className="text-muted-foreground">{t("ui.checkup.reason.small_group")}</span>;
  const place = `${item.percentile * 100}%`;
  return <>
    <span aria-hidden className="relative my-1.5 block h-1 min-w-20 rounded-full bg-border">
      <span className="absolute top-1/2 size-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-foreground"
        style={{ left: place }} />
    </span>
    <span className={SMALL}>{t(`ui.checkup.rank.${item.compared}`,
      { share: `${Math.round(item.percentile * 100)}%`, count: item.group_size })}</span>
  </>;
}

function result(t: TFunction, item: CheckupItem) {
  if (item.state === "not_applicable") return <span className="text-muted-foreground">{t("ui.checkup.result.not_applicable")}</span>;
  if (item.state === "missing") return <>
    <span className="text-muted-foreground">{t("ui.checkup.result.missing")}</span>
    <span className={SMALL}>{t(`ui.checkup.reason.${item.reason ?? "no_value"}`)}</span></>;
  if (item.below == null) return <span className="text-muted-foreground">{t("ui.checkup.result.unknown")}</span>;
  if (!item.below) return t("ui.checkup.result.pass");
  return <><Tag tone="warn">{t("ui.checkup.result.below")}</Tag>
    <span className={SMALL}>{t(`ui.checkup.fact.${item.key}`)}</span></>;
}

function dated(t: TFunction, item: CheckupItem) {
  if (item.session) return t("ui.checkup.session", { session: day(item.session) });
  if (!item.end) return "—";
  return <>
    <span className="block">{t("ui.checkup.period_end", { end: day(item.end) })}</span>
    {item.filed && <span className="block">{t("ui.checkup.filed", { filed: day(item.filed) })}</span>}
  </>;
}

function Items({ data }: { data: Checkup }) {
  const { t } = useTranslation();
  return (
    <Table label={t("ui.checkup.title")} data-checkup-items>
      <TableHeader><TableRow>
        <TableHead name>{t("ui.checkup.col.item")}</TableHead>
        <TableHead numeric>{t("ui.checkup.col.value")}</TableHead>
        <TableHead>{t("ui.checkup.col.rank")}</TableHead>
        <TableHead>{t("ui.checkup.col.result")}</TableHead>
        <TableHead>{t("ui.checkup.col.date")}</TableHead>
      </TableRow></TableHeader>
      <TableBody>
        {data.items.map((item) => <TableRow key={item.key} data-checkup-item={item.key} data-state={item.state}
          data-below={item.below ?? undefined}>
          <TableCell name className="min-w-40">{t(`ui.checkup.item.${item.key}`)}
            <span className={SMALL}>{t("ui.checkup.threshold", { bar: t(`ui.checkup.bar.${item.key}`) })}</span></TableCell>
          <TableCell numeric className="font-medium"><Value item={item} /></TableCell>
          <TableCell className="w-1/4 min-w-36">{rank(t, item)}</TableCell>
          <TableCell className="min-w-36">{result(t, item)}</TableCell>
          <TableCell className="text-caption whitespace-nowrap text-muted-foreground tabular-nums">{dated(t, item)}</TableCell>
        </TableRow>)}
      </TableBody>
    </Table>
  );
}

/** How many items miss their bar, and which. */
function Answer({ issuer, data }: { issuer: string; data: Checkup }) {
  const { t } = useTranslation();
  const missed = data.items.filter((item) => item.below).map((item) => t(`ui.checkup.short.${item.key}`));
  const notes = [t("ui.checkup.as_of", { session: day(data.as_of) }),
    data.sector_source === "yahoo" && t("ui.checkup.sector_yahoo"),
    data.financials?.shares_source === "average" && t("ui.checkup.shares_average")].filter(Boolean);
  return (
    <Conclusion id={issuer} note={notes.join(" · ")} figures={[
      { key: "below", label: t("ui.checkup.figure.below"), value: String(data.below) },
      { key: "judged", label: t("ui.checkup.figure.judged"), value: String(data.judged) },
    ]}>
      <span data-checkup-summary>{t(missed.length ? "ui.checkup.answer" : "ui.checkup.answer_none", {
        judged: data.judged, count: data.below, items: missed.join(t("format.list_separator")) })}</span>
    </Conclusion>
  );
}

/** What the figures are, and what they are not. */
function Notes({ data }: { data: Checkup | undefined }) {
  const { t } = useTranslation();
  const health = data && !data.financial
    && data.items.some((item) => item.key === "gross_profit" && item.state === "not_applicable");
  return (
    <Card id="checkup-notes" title={t("ui.checkup.note.disclaimer")}>
      <div className="space-y-1.5 text-caption text-muted-foreground" data-checkup-notes>
        <p>{t("ui.checkup.note.purpose")}</p>
        {data?.financial && <p>{t("ui.checkup.not_applicable_note")}</p>}
        {health && <p>{t("ui.checkup.health_insurer_note")}</p>}
        <p>{t("ui.checkup.note.bars")}</p>
        <p>{t("ui.checkup.note.sources")}</p>
      </div>
    </Card>
  );
}

/** A company's checkup: how many of nine items miss a lenient bar, each item among the members it
 * is compared with, and five years of quarters. */
export function CheckupView({ issuer }: { issuer: string }) {
  const { t } = useTranslation();
  const read = useCheckup(issuer);
  const data = read.data;
  const ready = data?.state === "ready" ? data : undefined;
  const waiting = (checkup: Checkup) => checkup.state !== "ready" && (
    <div data-checkup-state={checkup.state}><EmptyState compact title={t(`ui.checkup.state.${checkup.state}`)} /></div>);
  return (
    <div data-checkup-view className="contents">
      <EntityStudy answer={ready ? <Answer issuer={issuer} data={ready} />
        : !data && !read.error && <ConclusionSkeleton figures={2} note />}>
        <Cell span={8} mid={12}>
          <Card id="checkup" title={t("ui.checkup.title")} note={ready && t("ui.checkup.rank_note")}>
            <ReadState read={read} skeleton="list">
              {(checkup) => waiting(checkup) || <Items data={checkup} />}
            </ReadState>
          </Card>
        </Cell>
        {ready && <Cell span={4} mid={12}>
          <Card id="checkup-history" title={t("ui.checkup.history.title")}><Quarters quarters={ready.history} /></Card>
        </Cell>}
        <Cell span={12}><Notes data={data} /></Cell>
      </EntityStudy>
    </div>
  );
}
