import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { ExternalLink } from "lucide-react";
import { formatNumber } from "@/lib/format";
import type { StatusTone } from "@/lib/supplement";
import { Tag } from "@/components/ui/tag";

/** The name of one of the page's four steps, with its number for the eye. */
export function StepTitle({ step, children }: { step: number; children: ReactNode }) {
  return (
    <span className="inline-flex items-center gap-2">
      <span aria-hidden className="grid size-5 shrink-0 place-items-center rounded-full bg-foreground text-caption font-semibold text-background">{step}</span>
      {children}
    </span>
  );
}

/** A status in words, and beside it what the AI itself marked as uncertain. */
export function Status({ tone, struck = false, uncertain = false, children }: {
  tone: StatusTone; struck?: boolean; uncertain?: boolean; children: string;
}) {
  const { t } = useTranslation();
  return (
    <span className="inline-flex max-w-full flex-wrap gap-1">
      <Tag tone={tone} className={struck ? "line-through" : undefined}>{children}</Tag>
      {uncertain && <Tag tone="doubt">{t("ui.supplement.preview.uncertain")}</Tag>}
    </span>
  );
}

/** A per-share amount as given, up to six decimals. */
export const amount = (value: number | null | undefined) => formatNumber(value, 6);

export function SourceLink({ source, url }: { source?: string | null; url?: string | null }) {
  if (!source && !url) return <span className="text-muted-foreground">—</span>;
  if (!url) return <span>{source}</span>;
  return (
    <a href={url} target="_blank" rel="noreferrer noopener" title={url}
      className="inline-flex max-w-44 items-center gap-1 underline underline-offset-2">
      <span className="truncate">{source || url}</span>
      <ExternalLink aria-hidden className="size-3 shrink-0" />
    </a>
  );
}
