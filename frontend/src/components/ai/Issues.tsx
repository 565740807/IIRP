import { useTranslation } from "react-i18next";
import { CircleAlert, TriangleAlert } from "lucide-react";
import { tm } from "@/i18n";
import type { PastedIssue } from "@/lib/pastedJson";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";

/** ``line``: where it is in the pasted text, from 1; without one it is about the whole answer. */
export type Issue = PastedIssue & { line?: number | null };

const ROW = "min-w-0 px-2 py-1 text-left text-caption [overflow-wrap:anywhere]";

function Words({ issue, link = false }: { issue: Issue; link?: boolean }) {
  const { t } = useTranslation();
  const { line, index, field, message } = issue;
  const place = [line ? t("ui.ai.line", { line }) : null, index ? t("ui.ai.item", { index }) : null]
    .filter(Boolean).join(" · ");
  return (
    <span className="min-w-0">
      {place && <strong className={cn("mr-1.5 font-semibold tabular-nums", link && "underline underline-offset-2")}>{place}</strong>}
      {field && <code className="mr-1.5">{field}</code>}
      {tm(message)}
    </span>
  );
}

/**
 * What the check found in a pasted answer: what must be corrected (``error``), or what to look at
 * and may stay (``warning``). One with a line is a button that shows it (``onLine``).
 */
export function Issues({ issues, tone, onLine }: {
  issues: readonly Issue[];
  tone: "error" | "warning";
  onLine?: (line: number) => void;
}) {
  const { t } = useTranslation();
  if (!issues.length) return null;
  const error = tone === "error";
  const Icon = error ? CircleAlert : TriangleAlert;
  return (
    <div role={error ? "alert" : "status"} data-issues={tone}
      className={cn("rounded-control p-1.5", error ? "bg-destructive/5 text-destructive" : "bg-warn-soft text-warn")}>
      <p className="flex items-center gap-1.5 px-2 py-1 text-table font-semibold">
        <Icon className="size-3.5 shrink-0" aria-hidden />
        {t(error ? "ui.ai.errors" : "ui.ai.warnings", { count: issues.length })}
      </p>
      <ul className="max-h-60 overflow-y-auto">
        {issues.map((issue, index) => (
          <li key={index}>
            {issue.line && onLine ? (
              <Button variant="ghost" data-issue-line={issue.line} title={t("ui.ai.show_line")}
                onClick={() => onLine(issue.line!)}
                className={cn(ROW, "h-auto min-h-control w-full justify-start rounded-md font-normal",
                  "whitespace-normal hover:bg-popover hover:text-inherit")}>
                <Words issue={issue} link />
              </Button>
            ) : <p className={ROW}><Words issue={issue} /></p>}
          </li>
        ))}
      </ul>
    </div>
  );
}
