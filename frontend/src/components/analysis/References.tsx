import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { BENCHMARKS, benchmarkName, type Basis, type SectorReference } from "@/lib/analysis";
import { tm } from "@/i18n";
import { customReference, useTickerReview } from "@/lib/tickerReview";
import { TickerReview } from "@/components/analysis/TickerReview";
import { Field } from "@/components/ui/field";
import { InfoTip } from "@/components/ui/info";
import { Input } from "@/components/ui/input";
import { RadioGroup } from "@/components/ui/radio-group";
import { Select } from "@/components/ui/select";

/** Each control keeps an unfinished custom ticker local until it is valid. */
export function ReferenceChoice({ value, onChange, sector = false, onValidity, onEdit }: { value: string | null; onChange: (value: string | null) => void; sector?: boolean; onValidity?: (valid: boolean) => void; onEdit?: () => void }) {
  const { t } = useTranslation();
  const presets: readonly string[] = sector ? ["auto", "industry_group"] : BENCHMARKS;
  const choiceOf = (v: string | null) => v === null ? "none" : presets.includes(v) ? v : "other";
  const [choice, setChoice] = useState(choiceOf(value));
  const [other, setOther] = useState(choiceOf(value) === "other" ? value ?? "" : "");
  useEffect(() => { setChoice(choiceOf(value)); if (choiceOf(value) === "other") setOther(value ?? ""); }, [value, sector]); // eslint-disable-line react-hooks/exhaustive-deps
  const label = t(sector ? "ui.analysis.form.sector_benchmark" : "ui.analysis.form.benchmark");
  const review = useTickerReview(choice === "other" ? other.trim() : "");
  const commit = () => { onChange(other.trim().toUpperCase()); };
  const box = <Input value={other} placeholder={t("ui.analysis.form.benchmark_other")}
    aria-label={t(sector ? "ui.analysis.form.sector_other" : "ui.analysis.form.benchmark_other")}
    className="w-full uppercase placeholder:normal-case"
    onFocus={() => {
      if (choice !== "other") onEdit?.();
      setChoice("other");
      onValidity?.(!!other.trim());
    }}
    onChange={(event) => {
      onEdit?.();
      setOther(event.target.value.toUpperCase());
      onValidity?.(!!event.target.value.trim());
    }}
    onBlur={() => {
      commit();
      if (other.trim() && customReference(other.trim(), sector)) void review.check();
    }}
    onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); commit(); } }} />;
  return (
    <Field stack group name={label} note={sector ? t("ui.analysis.sector.hint") : undefined}>
      <RadioGroup name={sector ? "sector-benchmark" : "market-benchmark"} label={label} value={choice}
        onValue={(key) => {
          onEdit?.();
          setChoice(key);
          onValidity?.(key !== "other" || !!other.trim());
          if (key === "none") onChange(null);
          else if (key !== "other") onChange(key);
          else if (other.trim()) commit();
        }}
        options={[
          ...presets.map((key) => ({ value: key,
            label: sector ? t(`ui.analysis.sector.choice.${key}`) : benchmarkName(key) })),
          { value: "none", label: t("ui.analysis.form.benchmark_none") },
          { value: "other", label: t("ui.analysis.form.other"), beside: box },
        ]} />
      {choice === "other" && <TickerReview text={other} review={review}
        onCorrect={(value) => { onEdit?.(); setOther(value); onChange(value); }} />}
    </Field>
  );
}

/** What the distributions and rankings measure: the change itself, or over the market or the sector. */
export function BasisChoice({ value, onChange, benchmark, sector }: { value: Basis; onChange: (value: Basis) => void; benchmark: boolean; sector: boolean }) {
  const { t } = useTranslation();
  return (
    <label className="inline-flex items-center gap-2 text-caption whitespace-nowrap text-muted-foreground">
      {t("ui.analysis.basis.label")}
      <Select aria-label={t("ui.analysis.basis.label")} value={value} onValue={onChange}
        options={(["absolute", "market", "sector"] as const).map((key) => ({ value: key,
          label: t(`ui.analysis.basis.${key}`),
          disabled: key === "market" && !benchmark || key === "sector" && !sector }))} />
    </label>
  );
}

/** The sector ETF an analysis compares a stock with and where its sector comes from; nothing for one
 * without a sector to compare with (an index fund). */
export function SectorBadge({ reference, selected = false }: { reference?: SectorReference | null; selected?: boolean }) {
  const { t } = useTranslation();
  if (!reference?.symbol) return null;
  return <span data-sector-badge className={`ml-1.5 inline-flex items-center gap-1 text-caption font-normal ${selected ? "text-current" : "text-muted-foreground"}`} title={reference.reason ? tm(reference.reason) : t(`ui.analysis.sector.source.${reference.source}`)}>{reference.symbol} · {t(`ui.analysis.sector.source.${reference.source}`)}</span>;
}

/** The sector a result compares with, in one short line; without one, whether it has none or it is
 * not known yet. A fallback or the reason is on the ⓘ. */
export function SectorNote({ reference, included }: { reference?: SectorReference | null; included?: boolean }) {
  const { t } = useTranslation();
  if (!included) return <span className="inline-flex items-center gap-1 text-caption text-muted-foreground">{t("ui.analysis.sector.legacy_short")}<InfoTip>{t("ui.analysis.sector.legacy")}</InfoTip></span>;
  if (!reference) return null;
  const notes = [reference.fallback ? t("ui.analysis.sector.fallback") : null, reference.reason ? tm(reference.reason) : null].filter(Boolean);
  const none = reference.status === "sector_unavailable" ? "not_applicable" : "undetermined";
  return <span data-sector-note className="inline-flex items-center gap-1 text-caption text-muted-foreground">{t("ui.analysis.form.sector_benchmark")}
    {reference.symbol ? <SectorBadge reference={reference} /> : <span className="ml-1.5">{t(`ui.analysis.sector.${none}`)}</span>}
    {notes.length > 0 && <InfoTip>{notes.join(" · ")}</InfoTip>}</span>;
}
