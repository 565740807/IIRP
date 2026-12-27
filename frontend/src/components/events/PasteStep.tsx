import { useMemo, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Check, Table2 } from "lucide-react";
import type { Schemas } from "@/lib/api-client";
import { eventsJson, type EventKind } from "@/lib/events";
import { placeIssues } from "@/lib/pastedJson";
import { AnswerBox } from "@/components/ai/AnswerBox";
import { Button } from "@/components/ui/button";
import { Part } from "@/components/events/InputParts";
import { PreviewDialog } from "@/components/events/PreviewDialog";

export type Validation = Schemas["EventValidateOutput"];

/** ③ Paste the JSON from the other AI: checked as it is pasted, each problem listed by its line. */
export function PasteStep({ kind, text, setText, checked, error, onChecked, children }: {
  kind: EventKind; text: string; setText: (text: string) => void;
  checked: Validation | null; error: Error | null; onChecked: () => void;
  /** What comes next: its name and saving it. */
  children?: ReactNode;
}) {
  const { t } = useTranslation();
  const [preview, setPreview] = useState(false);
  const [errors, warnings] = useMemo(() => checked ? [
    checked.valid ? [] : placeIssues(text, checked.errors),
    checked.valid ? placeIssues(text, checked.warnings) : [],
  ] : [[], []], [checked, text]);
  return (
    <Part title={t("ui.events.step.paste")}>
      <AnswerBox label={t("ui.events.paste.label")} value={text} onValue={setText}
        placeholder={'{"events":[{"ticker":"AAPL","date":"2025-10-30","session":"after_close", …}]}'}
        checking={!!text.trim() && !checked && !error} errors={errors} warnings={warnings}
        error={error} onRetry={onChecked}>
        {checked?.valid && (
          <div className="flex flex-wrap items-center gap-2 text-table">
            <span className="flex min-w-0 items-center gap-1.5">
              <Check className="size-4 shrink-0 text-ok" aria-hidden />
              <span className="min-w-0 [overflow-wrap:anywhere]">{t("ui.events.paste.valid", { count: checked.events.length, tickers: checked.tickers.join(", ") })}</span>
            </span>
            <Button size="control" variant="secondary" className="ml-auto" onClick={() => setPreview(true)}>
              <Table2 />{t("ui.events.paste.preview")}
            </Button>
          </div>
        )}
      </AnswerBox>
      {checked?.valid && (
        <PreviewDialog
          kind={kind}
          open={preview}
          onOpenChange={setPreview}
          title={t("ui.events.paste.preview_title", { count: checked.events.length })}
          events={checked.events}
          onChecked={onChecked}
          onSave={(events) => {
            // The edited list becomes the pasted text, which is checked again.
            setText(eventsJson(events));
            setPreview(false);
          }}
        />
      )}
      {children}
    </Part>
  );
}
