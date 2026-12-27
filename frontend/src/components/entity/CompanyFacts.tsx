import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { tm } from "@/i18n";
import { Card } from "@/components/ui/card";
import { FactList, type Fact } from "@/components/ui/fact-list";
import { filedTicker } from "@/lib/insider";
import { DEFAULT_STATE, sectorSearch } from "@/lib/sectorState";
import type { useClassification } from "./useClassification";
import { useFetchWords, type SecFetchState } from "./SecFetch";
import type { EntityHistoryRead } from "./useEntityHistory";

/** What a company is: its sector and industry group with their funds and where that comes from,
 * its SEC number, the code its filings write, and the state of its filings here. */
export function CompanyFacts({ read, classification: { data: sector, checking }, fetch }: {
  read: EntityHistoryRead;
  classification: ReturnType<typeof useClassification>;
  fetch: SecFetchState;
}) {
  const { t } = useTranslation();
  const { data, id } = read;
  const words = useFetchWords(fetch);
  const filed = filedTicker(data?.entity.ticker, data?.entity.issuer_ticker_raw);
  const cik = String(Number(id) || id);
  const facts: (Fact | false | "" | null | undefined)[] = [
    sector && { key: "sector", label: t("ui.classification.label"), value: sector.sector ? <>
      <Link data-stock-sector className="hover:underline"
        to={`/sectors?${sectorSearch({ ...DEFAULT_STATE, level: "group", sector: sector.sector.id })}`}>
        {t(`ui.sectors.name.${sector.sector.id}`)}</Link> · {sector.sector.etf}</>
      : t(checking ? "ui.classification.checking" : "ui.classification.none"),
      info: sector.sector ? t(`ui.classification.source.${sector.source}`) : undefined },
    sector?.industry_group && { key: "group", label: t("ui.entity.facts.group"), value: <>
      {t(`ui.sectors.group.${sector.industry_group.id}`)}
      {sector.industry_group.etf && ` · ${sector.industry_group.etf}`}</> },
    sector?.removed_on && { key: "removed", label: t("ui.entity.facts.index"),
      value: t("ui.long_prices.removed", { date: sector.removed_on }) },
    { key: "cik", label: "CIK", value: cik },
    filed && { key: "filed", label: t("ui.entity.facts.code"), value: t("ui.ticker.filed", { raw: filed }) },
    { key: "filings", label: t("ui.entity.facts.filings"), value: <span title={tm(fetch.fetch?.error) || undefined}>
      {words ?? t(data?.status === "NOT_FETCHED" ? "ui.entity.fetch.missing_local" : "ui.entity.fetch.local_only",
        { cik: id })}</span> },
  ];
  return (
    <Card plain id="facts" title={t("ui.entity.facts.title")}>
      <FactList facts={facts.filter((fact): fact is Fact => !!fact)} />
    </Card>
  );
}
