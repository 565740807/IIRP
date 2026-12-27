import { useEffect, useState, type ReactNode } from "react";
import { useMutation } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Check, ChevronLeft, ChevronRight, Copy, Eye, LoaderCircle, Pencil, RotateCcw } from "lucide-react";
import { copyText } from "@/lib/clipboard";
import { useDraft } from "@/lib/drafts";
import { formatLocal } from "@/lib/format";
import { Button } from "@/components/ui/button";
import { IconButton } from "@/components/ui/icon-button";
import { Textarea } from "@/components/ui/input";
import { LargeView } from "@/components/ui/large-view";
import { Segmented } from "@/components/ui/segmented";

export type PromptLanguage = "en" | "zh";
export type PromptTemplate = {
  text: string;
  is_default: boolean;
  updated_at?: string | null;
  /** The built-in template has changed since the reader saved their own. */
  default_changed?: boolean;
};
export type PromptBatch = {
  batch: number; batches: number; rule?: string; busy?: boolean; onTurn: (step: 1 | -1) => void;
};

const LANGUAGES = [{ value: "en", label: "English" }, { value: "zh", label: "中文" }] as const;

/**
 * A prompt to copy into another AI: its language, the copy, the whole text, and the template
 * behind it to edit or restore. ``text`` is the template filled in; until it is ready, null.
 * Without ``onSave`` the template is only read. Edits not saved yet are kept (``name`` tells the
 * templates apart); Esc, the close button and Cancel drop them, a click beside the window does not.
 */
export function PromptBox({ name, title, text, ready = text !== null, template, language, onLanguage, placeholders, changedNote,
  beforeCopy, onSave, onReset, batch, children }: {
  name: string;
  /** Of the window with the whole text. */
  title: string;
  text: string | null;
  /** Whether it can go out yet: something it needs may still be missing. */
  ready?: boolean;
  template: PromptTemplate | undefined;
  language: PromptLanguage;
  onLanguage: (language: PromptLanguage) => void;
  /** What the words in braces stand for. */
  placeholders: ReactNode;
  /** What is new in the built-in template. */
  changedNote: string;
  /** Whether what the prompt was filled with may go out; false keeps it. */
  beforeCopy?: () => Promise<boolean>;
  onSave?: (text: string) => Promise<unknown>;
  onReset?: () => Promise<unknown>;
  /** A long list goes out in several prompts. */
  batch?: PromptBatch;
  children?: ReactNode;
}) {
  const { t } = useTranslation();
  const [copied, setCopied] = useState(false);
  const [open, setOpen] = useState(false);
  const [stored, setStored] = useDraft(`prompt.${name}`);
  // The template being edited; null while the filled-in prompt is shown.
  const [draft, setDraft] = useState<string | null>(null);
  const changed = draft !== null && draft !== template?.text;
  const edit = (next: string) => { setDraft(next); setStored(next === template?.text ? "" : next); };
  const end = () => { setStored(""); setDraft(null); };
  const save = useMutation({ mutationFn: (next: string) => onSave!(next), onSuccess: end });
  const reset = useMutation({ mutationFn: () => onReset!(), onSuccess: end });
  const saving = save.isPending || reset.isPending;
  const failed = save.error ?? reset.error;
  useEffect(() => { setCopied(false); }, [text]);
  // Another template (the other language): what went wrong with the last one is not about it.
  useEffect(() => { save.reset(); reset.reset(); }, [name]);
  const show = () => { setDraft(onSave && stored ? stored : null); setOpen(true); };
  const close = () => { setOpen(false); if (draft !== null) end(); save.reset(); reset.reset(); };
  const copy = async (place: HTMLElement) => {
    if (text === null || !ready || (beforeCopy && !await beforeCopy())) return;
    if (await copyText(text, place)) {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } else {
      // Without access to the clipboard the whole text opens, to be copied by hand.
      setDraft(null);
      setOpen(true);
    }
  };
  const copyButton = (
    <Button size="control" disabled={!ready}
      onClick={(event) => void copy(event.currentTarget.parentElement!)}>
      {copied ? <Check /> : <Copy />}
      {t(copied ? "ui.ai.prompt.copied" : "ui.ai.prompt.copy")}
    </Button>
  );
  return (
    <div data-prompt-box className="flex w-full min-w-0 flex-col items-start gap-2.5">
      <Segmented label={t("ui.ai.prompt.language")} options={LANGUAGES} value={language}
        onValue={onLanguage} disabled={saving} />
      {children}
      <div className="flex max-w-full flex-wrap items-center gap-2">
        {copyButton}
        <Button size="control" variant="secondary" onClick={show} disabled={!template}>
          {onSave ? <Pencil /> : <Eye />}
          {t(onSave ? "ui.ai.prompt.view_edit" : "ui.ai.prompt.view")}
        </Button>
        {batch && batch.batches > 1 && (
          <span data-batch title={batch.rule} className="flex items-center gap-0.5 text-table tabular-nums">
            <IconButton label={t("ui.ai.prompt.previous")} disabled={batch.batch <= 1 || batch.busy}
              onClick={() => batch.onTurn(-1)}><ChevronLeft /></IconButton>
            {t("ui.ai.prompt.batch", { batch: batch.batch, batches: batch.batches })}
            <IconButton label={t("ui.ai.prompt.next")} disabled={batch.batch >= batch.batches || batch.busy}
              onClick={() => batch.onTurn(1)}><ChevronRight /></IconButton>
          </span>
        )}
      </div>
      {template && (
        <p className="text-caption text-muted-foreground">
          {template.is_default ? t("ui.ai.prompt.default")
            : t("ui.ai.prompt.custom", { time: formatLocal(template.updated_at) })}
        </p>
      )}
      {onReset && template?.default_changed && (
        <div role="status" className="space-y-2 rounded-control bg-warn-soft px-3 py-2.5 text-caption text-warn">
          <p>{changedNote}</p>
          <Button size="control" variant="outline" disabled={saving}
            onClick={() => window.confirm(t("ui.ai.prompt.reset_confirm")) && reset.mutate()}>
            <RotateCcw />{t("ui.ai.prompt.reset")}
          </Button>
        </div>
      )}
      {!open && failed && <p role="alert" className="text-table text-destructive">{failed.message}</p>}
      <LargeView open={open} title={title} keepOpen={changed}
        onOpenChange={(next) => { if (!next) close(); }}>
        <div className="flex min-h-0 flex-1 flex-col gap-2.5">
          <p className="text-table text-muted-foreground">{placeholders}</p>
          {draft !== null ? (
            <Textarea aria-label={t("ui.ai.prompt.edit")} value={draft} disabled={saving}
              onChange={(event) => edit(event.target.value)}
              className="min-h-40 flex-1 resize-none font-mono" />
          ) : (
            <Textarea readOnly aria-label={t("ui.ai.prompt.filled")} value={text ?? template?.text ?? ""}
              className="min-h-40 flex-1 resize-none font-mono" />
          )}
          {failed && <p role="alert" className="text-table text-destructive">{failed.message}</p>}
          <div className="flex flex-wrap items-center justify-end gap-2">
            {draft !== null ? (
              <>
                {changed && <span role="status" className="mr-auto text-caption text-muted-foreground">
                  {t("ui.ai.prompt.unsaved")}</span>}
                <Button size="control" variant="ghost" disabled={template?.is_default || saving}
                  onClick={() => reset.mutate()}><RotateCcw />{t("ui.ai.prompt.reset")}</Button>
                <Button size="control" variant="secondary" disabled={saving} onClick={end}>{t("ui.cancel")}</Button>
                <Button size="control" disabled={!draft.trim() || saving} onClick={() => save.mutate(draft)}>
                  {save.isPending && <LoaderCircle className="motion-safe:animate-spin" />}
                  {t("ui.ai.prompt.save")}
                </Button>
              </>
            ) : (
              <>
                {onSave && <Button size="control" variant="secondary" onClick={() => setDraft(template?.text ?? "")}>
                  <Pencil />{t("ui.ai.prompt.edit")}</Button>}
                {copyButton}
              </>
            )}
          </div>
        </div>
      </LargeView>
    </div>
  );
}
