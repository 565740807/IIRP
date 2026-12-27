import { useCallback, useEffect, useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { TriangleAlert } from "lucide-react";
import { client, unwrap } from "@/lib/api-client";
import {
  MIN_CONTRAST, PRESET_ORDER, colorChoice, paletteOf, resolve, setColorChoice, usePalette, weakestContrast,
  type ColorChoice, type Palette, type Preset,
} from "@/lib/colors";
import { DISPLAY_KEY, useDisplaySettings } from "@/lib/display";
import { formatNumber } from "@/lib/format";
import { isDark } from "@/lib/theme";
import { Card } from "@/components/ui/card";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { RadioGroup } from "@/components/ui/radio-group";
import { SaveState } from "./SaveState";

/** Two candles, a gain and a loss, and buy/sell marks in one palette. */
function Preview({ palette }: { palette: Palette }) {
  return (
    <span className="flex shrink-0 items-center gap-2" aria-hidden>
      <svg viewBox="0 0 28 24" className="h-6 w-7 shrink-0">
        <line x1="7" y1="2" x2="7" y2="22" stroke={palette.up} strokeWidth="1.5" />
        <rect x="3" y="6" width="8" height="11" fill={palette.up} />
        <line x1="21" y1="3" x2="21" y2="21" stroke={palette.down} strokeWidth="1.5" />
        <rect x="17" y="7" width="8" height="10" fill={palette.down} />
      </svg>
      <span className="flex flex-col text-caption leading-4 font-semibold tabular-nums">
        <span style={{ color: palette.up }}>▲ +1.25%</span>
        <span style={{ color: palette.down }}>▼ −0.84%</span>
      </span>
      <span className="flex flex-col gap-0.5">
        <span className="h-1.5 w-8 rounded-full" style={{ background: palette.upSoft, boxShadow: `inset 3px 0 0 ${palette.up}` }} />
        <span className="h-1.5 w-8 rounded-full" style={{ background: palette.downSoft, boxShadow: `inset 3px 0 0 ${palette.down}` }} />
      </span>
    </span>
  );
}

function ContrastWarning({ side, color }: { side: "up" | "down"; color: string }) {
  const { t } = useTranslation();
  if (weakestContrast(color) >= MIN_CONTRAST) return null;
  return (
    <p className="flex gap-1.5 text-caption text-warn" role="status">
      <TriangleAlert className="mt-0.5 size-3.5 shrink-0" aria-hidden />
      {t("ui.settings.colors.low_contrast", {
        side: t(`ui.settings.colors.${side}`),
        ratio: formatNumber(weakestContrast(color), 1),
        minimum: formatNumber(MIN_CONTRAST, 1),
      })}
    </p>
  );
}

/** Up/down colors: four presets with previews; custom adds two color pickers and a contrast check. */
export function Colors() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const display = useDisplaySettings();
  const [choice, setChoice] = useState<ColorChoice>(() => display.data?.colors ?? colorChoice());
  const save = useMutation({
    // One after another: the last choice is the one kept.
    scope: { id: "display-colors" },
    mutationFn: (colors: ColorChoice) =>
      unwrap(client.PUT("/api/v1/display", { body: { colors: { preset: colors.preset, up: colors.up ?? null, down: colors.down ?? null } } })),
    onSuccess: (data) => queryClient.setQueryData(DISPLAY_KEY, data),
  });
  const timer = useRef<number | undefined>(undefined);
  const { mutate } = save;
  // A color still waiting to be saved is saved when the block goes away.
  const unsaved = useRef<ColorChoice | null>(null);
  const flush = useCallback(() => {
    window.clearTimeout(timer.current);
    if (unsaved.current) mutate(unsaved.current);
    unsaved.current = null;
  }, [mutate]);
  useEffect(() => flush, [flush]);
  // On a page opened here first the saved choice comes after the block; a choice made meanwhile stays.
  const touched = useRef(false);
  const stored = display.data?.colors;
  useEffect(() => { if (stored && !touched.current) setChoice(stored); }, [stored]);
  // A choice that could not be saved goes back to the one that is, also when that comes later.
  const { isError } = save;
  useEffect(() => {
    if (!isError || !stored) return;
    setChoice(stored);
    setColorChoice(stored);
  }, [isError, stored]);
  const choose = (next: ColorChoice, delay = 0) => {
    touched.current = true;
    setChoice(next);
    setColorChoice(next);
    unsaved.current = next;
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(flush, delay);
  };
  // Drawn again with the theme: each choice has its own pair in the dark one.
  usePalette();
  const dark = isDark();
  const custom = resolve({ preset: "custom", up: choice.up, down: choice.down });
  const pick = (preset: Preset) => {
    if (preset !== "custom") return choose({ ...choice, preset });
    // The first custom choice starts from the colors in use.
    const start = choice.up && choice.down ? custom : resolve(choice);
    choose({ preset, up: start.up, down: start.down });
  };
  return (
    <Card title={t("ui.settings.colors.title")} actions={<SaveState save={save} />}>
      <RadioGroup<Preset> name="color-preset" label={t("ui.settings.colors.title")} value={choice.preset} onValue={pick}
        options={PRESET_ORDER.map((preset) => ({
          value: preset,
          label: <span className="flex flex-wrap items-center gap-x-3 font-medium">
            <Preview palette={preset === "custom" ? paletteOf({ preset, up: custom.up, down: custom.down }, dark) : paletteOf({ preset }, dark)} />
            {t(`ui.settings.colors.preset.${preset}`)}
            <span className="text-caption font-normal text-muted-foreground">{t(`ui.settings.colors.note.${preset}`)}</span>
          </span>,
        }))} />
      {choice.preset === "custom" && (
        <div className="mt-2 grid gap-2 border-t pt-2.5" data-custom-colors>
          {(["up", "down"] as const).map((side) => (
            <Field key={side} name={t(`ui.settings.colors.${side}`)}>
              <Input type="color" value={custom[side]} className="w-14 cursor-pointer px-1 py-1"
                onChange={(event) => choose({ ...choice, preset: "custom", up: custom.up, down: custom.down, [side]: event.target.value }, 400)} />
              <code className="text-caption text-muted-foreground">{custom[side]}</code>
            </Field>
          ))}
          {dark ? <p className="text-caption text-muted-foreground">{t("ui.settings.colors.dark_custom")}</p> : <>
            <ContrastWarning side="up" color={custom.up} />
            <ContrastWarning side="down" color={custom.down} />
          </>}
        </div>
      )}
      <p className="mt-2 text-caption text-muted-foreground">{t("ui.settings.colors.hint")}</p>
      {save.error && <p role="alert" className="mt-1 text-caption text-destructive">{save.error.message}</p>}
    </Card>
  );
}
