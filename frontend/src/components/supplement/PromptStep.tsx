import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { client, unwrap } from "@/lib/api-client";
import { keepAcross } from "@/lib/keepRead";
import type { Kind } from "@/lib/supplement";
import { PromptBox, type PromptLanguage } from "@/components/ai/PromptBox";
import { Card } from "@/components/ui/card";
import { Tag } from "@/components/ui/tag";
import { StepTitle } from "./parts";

/** What a kind's filled prompt returns; the count label is the kind's own. */
type Filled = { text: string; placeholder_missing: boolean; batch: number; batches: number; batch_size: number; chosen: number };
type Body<C> = C & { language: PromptLanguage; batch: number };

/** The texts that name what is chosen: gaps for dividends, changes for index dates. */
const own = (kind: Kind, key: string) =>
  kind === "dividends" ? `ui.supplement.prompt.${key}` : `ui.supplement.index.prompt.${key}`;

/** The template of one kind and language, and how it is saved. */
function useTemplate(kind: Kind, language: PromptLanguage) {
  const queryClient = useQueryClient();
  const params = { path: { kind }, query: { language } };
  const template = useQuery({
    queryKey: ["supplement-prompt", kind, language],
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/supplements/{kind}/prompt", { params, signal })),
  });
  const kept = (data: NonNullable<typeof template.data>) => {
    queryClient.setQueryData(["supplement-prompt", kind, data.language], data);
    void queryClient.invalidateQueries({ queryKey: ["supplement-filled"] });
  };
  return {
    template,
    save: async (text: string) =>
      kept(await unwrap(client.PUT("/api/v1/supplements/{kind}/prompt", { params, body: { text } }))),
    reset: async () => kept(await unwrap(client.DELETE("/api/v1/supplements/{kind}/prompt", { params }))),
  };
}

/**
 * ② A kind's template filled by the server with one batch of the ticked items: copy or edit it.
 * ``choice`` is what decides the ticks (filters, statuses shown, base and flipped ids), not
 * the ticked ids, so the request stays small; ``ticked`` says whether any is ticked.
 */
export function PromptStep<C extends object, F extends Filled>({ kind, fill, choice, ticked, chosenLabel, language, onLanguage }: {
  kind: Kind; fill: (body: Body<C>, signal: AbortSignal) => Promise<F>; choice: C; ticked: boolean;
  chosenLabel: (filled: F) => string; language: PromptLanguage; onLanguage: (language: PromptLanguage) => void;
}) {
  const { t } = useTranslation();
  // A batch belongs to one choice: other ticks or filters start again from the first.
  const choiceKey = JSON.stringify(choice);
  const [paged, setPaged] = useState({ choice: choiceKey, batch: 1 });
  const batch = paged.choice === choiceKey ? paged.batch : 1;
  const { template, save, reset } = useTemplate(kind, language);
  const filledKey = ["supplement-filled", kind, language, choice, batch, template.data?.updated_at ?? null];
  const filled = useQuery({
    queryKey: filledKey,
    enabled: ticked && !!template.data,
    placeholderData: keepAcross(filledKey, 2, 3, 4, 5, "batch"),
    queryFn: ({ signal }) => fill({ ...choice, language, batch }, signal),
  });
  const data = ticked ? filled.data : undefined;
  const ready = !!data && !filled.isPlaceholderData;
  const text = ready ? data.text : null;
  const error = template.error ?? filled.error;
  return (
    <Card title={<StepTitle step={2}>{t("ui.supplement.prompt.title")}</StepTitle>} info={t("ui.supplement.prompt.how")}
      note={data && <Tag data-prompt-chosen className="tabular-nums">{chosenLabel(data)}</Tag>}>
      <PromptBox name={`supplement.${kind}.${language}`} title={t(own(kind, "dialog"))} text={text} template={template.data}
        language={language} onLanguage={onLanguage} placeholders={t(own(kind, "placeholders"), { gaps: "{{gaps}}" })}
        changedNote={t("ui.supplement.prompt.default_changed")} onSave={save} onReset={reset}
        batch={data && {
          batch: data.batch, batches: data.batches, busy: filled.isFetching,
          rule: t("ui.supplement.prompt.batch_rule", { chosen: data.chosen, size: data.batch_size }),
          // The server's batch: past the last (after a save) it gives the last.
          onTurn: (step) => setPaged({ choice: choiceKey, batch: data.batch + step }),
        }}>
        {data?.placeholder_missing && ready && (
          <p role="status" className="w-full rounded-control bg-warn-soft px-3 py-2 text-caption text-warn">
            {t(own(kind, "placeholder_missing"), { gaps: "{{gaps}}" })}
          </p>
        )}
        {error && <p role="alert" className="text-table text-destructive">{error.message}</p>}
        <pre data-filled-prompt tabIndex={0} aria-label={t("ui.supplement.prompt.filled")}
          className="h-40 w-full overflow-auto rounded-control bg-muted p-2.5 font-mono text-caption whitespace-pre-wrap [overflow-wrap:anywhere]">
          {ticked ? text : t(own(kind, "none_chosen"))}
        </pre>
      </PromptBox>
    </Card>
  );
}
