import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import { LoaderCircle } from "lucide-react";
import type { Schemas } from "@/lib/api-client";
import { placeIssues } from "@/lib/pastedJson";
import { AnswerBox } from "@/components/ai/AnswerBox";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { StepTitle } from "./parts";

type Issue = Schemas["SupplementIssue"];

/** ③ The AI's answer pasted here; checking only previews it against the saved data. ``list``: the
 * key that holds the items of this kind's answer. */
export function PasteStep({ text, onText, onCheck, checking, checked, error, placeholder, list }: {
  text: string; onText: (text: string) => void; onCheck: () => void; checking: boolean;
  checked: { errors: Issue[]; warnings: Issue[] } | null; error: Error | null; placeholder: string; list: string;
}) {
  const { t } = useTranslation();
  const [errors, warnings] = useMemo(() => checked
    ? [placeIssues(text, checked.errors, list), placeIssues(text, checked.warnings, list)] : [[], []], [checked, text, list]);
  return (
    <Card title={<StepTitle step={3}>{t("ui.supplement.paste.title")}</StepTitle>}>
      <AnswerBox label={t("ui.supplement.paste.label")} value={text} onValue={onText} rows={8} placeholder={placeholder}
        errors={errors} warnings={warnings} error={error}>
        <div className="flex flex-wrap items-center gap-2">
          <Button size="control" disabled={!text.trim() || checking} onClick={onCheck}>
            {checking && <LoaderCircle className="motion-safe:animate-spin" />}
            {t("ui.supplement.paste.check")}
          </Button>
          <Button size="control" variant="ghost" disabled={!text} onClick={() => onText("")}>{t("ui.supplement.paste.clear")}</Button>
          <span className="text-caption text-muted-foreground">{t("ui.supplement.paste.only_preview")}</span>
        </div>
      </AnswerBox>
    </Card>
  );
}
