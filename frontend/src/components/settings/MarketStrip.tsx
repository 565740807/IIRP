import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { tm } from "@/i18n";
import { client, unwrap } from "@/lib/api-client";
import { DISPLAY_KEY, useDisplaySettings } from "@/lib/display";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { ReadState } from "@/components/ui/read-state";
import { Checkbox } from "@/components/ui/switch";
import { SaveState } from "./SaveState";

/** Which instruments the home strip shows; each change is saved at once and the strip re-read. */
export function MarketStrip() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const query = useDisplaySettings();
  const display = query.data;
  const save = useMutation({
    scope: { id: "display-strip" },
    mutationFn: (symbols: string[]) => unwrap(client.PUT("/api/v1/display", { body: { market_strip: { symbols } } })),
    onSuccess: (data) => {
      queryClient.setQueryData(DISPLAY_KEY, data);
      void queryClient.invalidateQueries({ queryKey: ["home"] });
    },
  });
  const pending = save.isPending ? save.variables : null;
  const selected = new Set(pending ?? display?.market_strip.symbols);
  const defaults = display?.instruments.filter((item) => item.default).map((item) => item.symbol) ?? [];
  const isDefault = defaults.length === selected.size && defaults.every((symbol) => selected.has(symbol));
  const toggle = (symbol: string, on: boolean) => save.mutate(display!.instruments.map((item) => item.symbol)
    .filter((item) => item === symbol ? on : selected.has(item)));
  return (
    <Card title={t("ui.settings.strip.title")} actions={<>
      <SaveState save={save} />
      <Button size="control" variant="ghost" disabled={!display || isDefault || save.isPending} onClick={() => save.mutate(defaults)}>
        {t("ui.settings.strip.reset")}
      </Button>
    </>}>
      <ReadState read={query}>
        {({ instruments }) => (
          <div className="grid grid-cols-[repeat(auto-fill,minmax(min(14rem,100%),1fr))] gap-x-4" data-strip-choices>
            {instruments.map((item) => {
              const checked = selected.has(item.symbol);
              return (
                // At least one instrument stays on the strip.
                <Checkbox key={item.symbol} checked={checked} disabled={checked && selected.size === 1}
                  onChecked={(on) => toggle(item.symbol, on)} className="py-1">
                  <span className="flex min-w-0 flex-wrap items-baseline gap-x-2">
                    {tm(item.name)}
                    <span className="font-mono text-caption text-muted-foreground">{item.symbol}</span>
                    {(item.off_hours_only || !item.default) && (
                      <span className="text-caption text-muted-foreground">
                        {t(item.off_hours_only ? "ui.settings.strip.off_hours" : "ui.settings.strip.optional")}
                      </span>
                    )}
                  </span>
                </Checkbox>
              );
            })}
          </div>
        )}
      </ReadState>
      <p className="mt-2 text-caption text-muted-foreground">{t("ui.settings.strip.hint")}</p>
      {save.error && <p role="alert" className="mt-1 text-caption text-destructive">{save.error.message}</p>}
    </Card>
  );
}
