import { useRef, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { LoaderCircle } from "lucide-react";
import { Issues, type Issue } from "@/components/ai/Issues";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/input";

/** Marks a line of the box and brings it into view; lines do not wrap in it. */
function showLine(box: HTMLTextAreaElement, line: number) {
  const rows = box.value.split("\n");
  const from = rows.slice(0, line - 1).reduce((sum, row) => sum + row.length + 1, 0);
  box.focus();
  box.setSelectionRange(from, from + (rows[line - 1]?.length ?? 0));
  const height = parseFloat(getComputedStyle(box).lineHeight);
  box.scrollTop = Math.max(0, (line - 1) * height - box.clientHeight / 2 + height);
  box.scrollLeft = 0;
}

/**
 * The box for an AI's answer and what the check says of it: the problems by line, a click showing
 * the line, then ``children`` once it passes (how many items, the preview, the save). The page
 * keeps the text (lib/drafts) and checks it; ``placeIssues`` finds the lines of a JSON answer.
 */
export function AnswerBox({ label, value, onValue, placeholder, rows = 7, checking = false, errors = [],
  warnings = [], error, onRetry, children }: {
  /** Its name for a screen reader; a Field around it gives one too. */
  label?: string;
  value: string;
  onValue: (value: string) => void;
  placeholder?: string;
  rows?: number;
  checking?: boolean;
  errors?: readonly Issue[];
  warnings?: readonly Issue[];
  /** The check itself failed: nothing is known of the text. */
  error?: Error | null;
  onRetry?: () => void;
  children?: ReactNode;
}) {
  const { t } = useTranslation();
  const box = useRef<HTMLTextAreaElement>(null);
  const onLine = (line: number) => { if (box.current) showLine(box.current, line); };
  return (
    <div data-answer-box className="flex w-full min-w-0 flex-col gap-2">
      <Textarea ref={box} aria-label={label} rows={rows} wrap="off" spellCheck={false} value={value}
        placeholder={placeholder} aria-invalid={errors.length ? true : undefined}
        onChange={(event) => onValue(event.target.value)} className="font-mono" />
      {checking && (
        <p role="status" className="flex items-center gap-1.5 text-caption text-muted-foreground">
          <LoaderCircle className="size-3.5 motion-safe:animate-spin" aria-hidden />
          {t("ui.ai.checking")}
        </p>
      )}
      {error && (
        <div role="alert" className="flex flex-wrap items-center gap-2 text-table text-destructive">
          <p className="min-w-0">{error.message}</p>
          {onRetry && <Button size="control" variant="outline" onClick={onRetry}>{t("ui.view.retry")}</Button>}
        </div>
      )}
      <Issues issues={errors} tone="error" onLine={onLine} />
      <Issues issues={warnings} tone="warning" onLine={onLine} />
      {children}
    </div>
  );
}
