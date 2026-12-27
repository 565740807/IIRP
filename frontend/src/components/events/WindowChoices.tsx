import { useTranslation } from "react-i18next";
import { LoaderCircle } from "lucide-react";
import { InfoTip } from "@/components/ui/info";
import { ReferenceChoice } from "@/components/analysis/References";
import { NPicker } from "@/components/ui/n-picker";

/** n and the benchmark: they apply at once to the analysis shown, and to the next one. */
export function WindowChoices({
  n, setN, presets, defaultN, min, max, benchmark, setBenchmark, sectorBenchmark, setSectorBenchmark, onEdit, busy,
}: {
  n: number;
  setN: (n: number | null) => void;
  presets: number[];
  defaultN: number;
  min: number;
  max: number;
  benchmark: string | null;
  setBenchmark: (value: string | null) => void;
  sectorBenchmark: string | null;
  setSectorBenchmark: (value: string | null) => void;
  onEdit: () => void;
  busy: boolean;
}) {
  const { t } = useTranslation();
  return (
    <div className="space-y-3">
      <div className="flex items-center gap-1.5">
        <span className="text-body">{t("ui.events.n_label")}</span>
        <InfoTip>{t("ui.events.n_hint", { n })}</InfoTip>
        {busy && <LoaderCircle className="size-3 text-muted-foreground motion-safe:animate-spin" />}
        <div className="ml-auto" data-condition-field="n">
          <NPicker n={n} setN={setN} presets={presets} defaultN={defaultN} min={min} max={max} />
        </div>
      </div>
      <div data-condition-field="benchmark">
        <ReferenceChoice value={benchmark} onChange={setBenchmark} onEdit={onEdit} />
      </div>
      <div data-condition-field="sector">
        <ReferenceChoice value={sectorBenchmark} onChange={setSectorBenchmark} onEdit={onEdit}
          sector />
      </div>
    </div>
  );
}
