import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { Chip } from "@/components/ui/chip";
import { Input } from "@/components/ui/input";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";

export type NChoice = {
  n: number;
  setN: (n: number | null) => void;
  defaultN: number;
  presets: readonly number[];
  min: number;
  max: number;
};

/**
 * "Before and after n sessions" as one compact button; the common values, a
 * custom value and the way back to the default open under it.
 */
export function NPicker({
  n, setN, defaultN, presets, min, max, className,
}: NChoice & { className?: string }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const custom = !presets.includes(n);
  const [draft, setDraft] = useState(custom ? String(n) : "");
  useEffect(() => setDraft(custom ? String(n) : ""), [n, custom]);
  const choose = (value: number | null, close = true) => {
    setN(value);
    if (close) setOpen(false);
  };
  // Enter applies and closes; leaving the box applies and keeps the choices open.
  const apply = (close: boolean) => {
    const value = Number(draft);
    if (Number.isInteger(value) && value >= min && value <= max) choose(value, close);
    else setDraft(custom ? String(n) : "");
  };
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Chip menu data-n-picker title={t("ui.window.n_label")} label={t("ui.window.n_button", { n })}
          changed={n !== defaultN} className={className} />
      </PopoverTrigger>
      <PopoverContent align="start" className="w-auto max-w-[calc(100vw-1rem)] space-y-2 p-2">
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label={t("ui.window.n_label")}>
          {presets.map((value) => (
            <Chip key={value} label={value} pressed={n === value} onClick={() => choose(value)} />
          ))}
          <Input
            inputMode="numeric"
            aria-label={t("ui.window.n_custom")}
            placeholder={t("ui.window.n_custom_short")}
            value={draft}
            onChange={(event) => setDraft(event.target.value.replace(/\D/g, "").slice(0, 2))}
            onBlur={() => draft && draft !== String(n) && apply(false)}
            onKeyDown={(event) => event.key === "Enter" && apply(true)}
            className="w-20 text-center tabular-nums"
          />
        </div>
        {n !== defaultN && (
          <Button variant="link" size="control" onClick={() => choose(null)}>
            {t("ui.window.n_reset", { n: defaultN })}
          </Button>
        )}
      </PopoverContent>
    </Popover>
  );
}
