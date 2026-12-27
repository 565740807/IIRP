import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import i18n from "@/i18n";
import { client, unwrap } from "@/lib/api-client";
import { readDraft, useDraft, writeDraft } from "@/lib/drafts";
import { useContextWindow, type EventKind } from "@/lib/events";
import { PromptBox, type PromptLanguage } from "@/components/ai/PromptBox";
import { Field } from "@/components/ui/field";
import { Input, NumberInput } from "@/components/ui/input";
import { wholeNumber } from "@/components/ui/draft-input";
import { Select } from "@/components/ui/select";
import { ErrorState } from "@/components/ui/states";
import { Part } from "@/components/events/InputParts";
import { useTickerReview } from "@/lib/tickerReview";
import { TickerReview } from "@/components/analysis/TickerReview";
import { useGuest } from "@/lib/access";

function fill(template: string, values: Record<string, string>) {
  return Object.entries(values).reduce((text, [key, value]) => (value.trim() ? text.split(`{{${key}}}`).join(value.trim()) : text), template);
}

type ContextWindow = ReturnType<typeof useContextWindow>;

/** "1 month before, 2 weeks after" for the presets, else the days. */
function windowName(before: number, after: number) {
  return i18n.exists(`ui.events.context.preset_${before}_${after}`)
    ? i18n.t(`ui.events.context.preset_${before}_${after}`)
    : i18n.t("ui.events.context.days", { before, after });
}

/** The background window the prompt asks for; pasted context is checked against it. */
function ContextChoice({ span }: { span: ContextWindow }) {
  const { t } = useTranslation();
  const current = `${span.before},${span.after}`;
  const presets = span.presets.map(([before, after]) => ({ before, after }));
  const known = presets.some(({ before, after }) => `${before},${after}` === current);
  const options = [...(known ? [] : [{ before: span.before, after: span.after }]), ...presets]
    .map(({ before, after }) => ({ value: `${before},${after}`, label: windowName(before, after) }));
  return (
    <Field stack name={t("ui.events.context.label")}>
      <Select className="w-full" value={current} options={options}
        onValue={(value) => span.set(value.split(",").map(Number) as [number, number])} />
    </Field>
  );
}

type Mode = "earnings" | "earnings_context" | "custom";

/** The template of one purpose and language, and how it is saved. */
function useTemplate(mode: Mode, language: PromptLanguage) {
  const queryClient = useQueryClient();
  const params = { path: { kind: mode }, query: { language } };
  const query = useQuery({
    queryKey: ["event-prompt", mode, language],
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/events/prompts/{kind}", { params, signal })),
  });
  const kept = (data: { kind: string; language: string }) =>
    queryClient.setQueryData(["event-prompt", data.kind, data.language], data);
  return {
    query,
    save: async (text: string) =>
      kept(await unwrap(client.PUT("/api/v1/events/prompts/{kind}", { params, body: { text } }))),
    reset: async () => kept(await unwrap(client.DELETE("/api/v1/events/prompts/{kind}", { params }))),
  };
}

/** ① What to look for, and ② the prompt that asks another AI for it: copy, edit, or restore the default. */
export function PromptSteps({ kind, span, dates, hasSecDates, shown }: {
  kind: EventKind; span: ContextWindow; dates?: string; hasSecDates?: boolean;
  shown?: string[];
}) {
  const { t, i18n } = useTranslation();
  // A guest copies the built-in prompt; editing the saved one is the owner's.
  const guest = useGuest();
  const [language, setLanguage] = useState<PromptLanguage>(i18n.language === "zh" ? "zh" : "en");
  // What is asked for stays until it is asked; tickers that come with the page go first.
  const kept = `events.${kind}`;
  const [tickers, setTickers] = useState(shown?.join(", ") || readDraft(`${kept}.tickers`) || "AAPL");
  const changeTickers = (value: string) => { setTickers(value); writeDraft(`${kept}.tickers`, value); };
  const review = useTickerReview(tickers);
  const [years, setYears] = useDraft(`${kept}.years`);
  const [event, setEvent] = useDraft(`${kept}.event`);
  const [selectedMode, setSelectedMode] = useState<"earnings" | "earnings_context" | null>(null);
  const mode: Mode = kind === "custom" ? "custom"
    : selectedMode ?? (hasSecDates ? "earnings_context" : "earnings");
  const background = mode === "earnings_context";
  const { query: prompt, save, reset } = useTemplate(mode, language);
  const filled = prompt.data
    ? fill(prompt.data.text, { tickers, years: years || "8", event, confirmed_dates: dates ?? "", context_before_days: String(span.before), context_after_days: String(span.after) })
      + (background && dates && !prompt.data.text.includes("{{confirmed_dates}}") ? "\n\n" + i18n.getFixedT(language)("ui.events.dates.confirmed", { dates }) : "")
    : null;
  return (
    <>
    <Part title={t("ui.events.step.what")}>
      {kind === "earnings" && (
        <Field stack name={t("ui.events.dates.prompt_mode")}>
          <Select className="w-full" value={mode as "earnings" | "earnings_context"} onValue={setSelectedMode}
            options={[{ value: "earnings", label: t("ui.events.dates.ai_dates") },
              { value: "earnings_context", label: t("ui.events.dates.background") }]} />
        </Field>
      )}
      {!background && (
        <>
          <Field stack name={t("ui.analysis.form.tickers")}>
            <Input data-condition-field="prompt" value={tickers} spellCheck={false} autoComplete="off"
              onChange={({ target }) => changeTickers(target.value.toUpperCase())}
              onBlur={() => { if (tickers.trim()) void review.check(); }} className="w-full uppercase" />
          </Field>
          <TickerReview text={tickers} review={review} onCorrect={changeTickers} />
          <Field name={t("ui.events.prompt.years")}>
            <NumberInput type="number" min={1} max={30} value={years || "8"} className="w-20"
              accepts={(value) => wholeNumber(value, 1, 30)} onValue={setYears} />
          </Field>
        </>
      )}
      {kind === "custom" && (
        <Field stack name={t("ui.events.prompt.event")}>
          <Input value={event} placeholder={t("ui.events.prompt.event_placeholder")}
            onChange={({ target }) => setEvent(target.value)} className="w-full" />
        </Field>
      )}
      {background && !dates && <p className="text-caption text-muted-foreground">{t("ui.events.dates.no_dates")}</p>}
      <ContextChoice span={span} />
    </Part>
    <Part title={t("ui.events.step.prompt")}>
      <PromptBox key={mode} name={`events.${mode}.${language}`}
        title={`${t(`ui.events.prompt.title_${mode}`)} · ${language === "en" ? "English" : "中文"}`}
        text={filled} ready={filled !== null && !(background && !dates)}
        template={prompt.data} language={language} onLanguage={setLanguage}
        placeholders={t(background ? "ui.events.dates.placeholders" : kind === "earnings" ? "ui.events.prompt.placeholders_earnings" : "ui.events.prompt.placeholders_custom", { dates: "{{confirmed_dates}}", tickers: "{{tickers}}", years: "{{years}}", event: "{{event}}", before: "{{context_before_days}}", after: "{{context_after_days}}" })}
        changedNote={t("ui.events.prompt.default_changed")}
        beforeCopy={background ? undefined : async () => !!(await review.check())?.valid}
        onSave={guest ? undefined : save} onReset={guest ? undefined : reset} />
      {prompt.error && <ErrorState compact error={prompt.error} retry={() => void prompt.refetch()} retrying={prompt.isFetching} />}
      <ol className="list-decimal space-y-0.5 pl-4 text-caption text-muted-foreground">
        {([1, 2, 3] as const).map((step) => <li key={step}>{t(`ui.events.prompt.two_step_${step}`)}</li>)}
      </ol>
    </Part>
    </>
  );
}
