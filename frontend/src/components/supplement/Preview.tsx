import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { LoaderCircle } from "lucide-react";
import { tm } from "@/i18n";
import type { Schemas } from "@/lib/api-client";
import { cn } from "@/lib/utils";
import {
  previewCounts, previewLabel, previewTone, type PreviewItem, type PreviewStatus,
} from "@/lib/supplement";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tag } from "@/components/ui/tag";
import { SourceLink, Status, StepTitle, amount } from "./parts";

type Preview = Schemas["DividendPreviewOutput"];
type NoneRange = Schemas["DividendPreviewNone"];

/** Conflict, rejection, warnings and the AI's own note, as one line of facts. */
type Noted = {
  conflict?: string | null; replaces?: string | null; note?: string | null;
  issues: Schemas["SupplementIssue"][]; warnings: Schemas["SupplementIssue"][];
};

/** ``replaces``: what a replacing row says, unless its conflict already says so. */
export function Notes({ item, replaces = "ui.supplement.preview.replaces" }: { item: Noted; replaces?: string | null }) {
  const { t } = useTranslation();
  const parts = [
    item.conflict && tm(item.conflict),
    ...item.issues.map((issue) => tm(issue.message)),
    ...item.warnings.filter((issue) => issue.field !== "uncertain").map((issue) => tm(issue.message)),
    item.replaces && replaces && t(replaces),
    item.note,
  ].filter(Boolean);
  const line = parts.join(" · ");
  return <span title={line} className="line-clamp-2 min-w-44 text-caption whitespace-normal text-muted-foreground">{line}</span>;
}

/** A row that is refused is struck through; one the AI itself marked uncertain stands on its color. */
export const previewRow = (item: { status: string; uncertain?: boolean }) =>
  cn(item.uncertain && "bg-doubt-soft", item.status === "rejected" && "text-muted-foreground [&_[data-value]]:line-through");
const DATE = "whitespace-nowrap tabular-nums";

function ItemRow({ item }: { item: PreviewItem }) {
  const { t } = useTranslation();
  const nearby = item.yahoo_nearby.map((day) => `${day.date} · ${amount(day.amount)}`).join(", ");
  return (
    <TableRow data-preview={item.status} data-uncertain={item.uncertain || undefined} className={previewRow(item)}>
      <TableCell name data-value className="font-semibold">{item.ticker ?? item.symbol ?? "—"}</TableCell>
      <TableCell><Status tone={previewTone(item.status)} struck={item.status === "rejected"} uncertain={item.uncertain}>
        {t(previewLabel(item.status))}</Status></TableCell>
      <TableCell data-value className={DATE}>{item.ex_date ?? "—"}</TableCell>
      <TableCell numeric data-value data-column="amount">{amount(item.amount)}</TableCell>
      <TableCell data-value>{item.currency ?? "—"}</TableCell>
      <TableCell numeric data-value data-column="adjusted">{amount(item.adjusted_amount)}</TableCell>
      <TableCell numeric data-value>{amount(item.yahoo_amount)}</TableCell>
      <TableCell data-value className={DATE}>{nearby || "—"}</TableCell>
      <TableCell data-value className="whitespace-nowrap">{item.kind ? t(`ui.supplement.kind.${item.kind}`) : "—"}</TableCell>
      <TableCell data-value className={DATE}>{item.pay_date ?? "—"}</TableCell>
      <TableCell><SourceLink source={item.source} url={item.url} /></TableCell>
      <TableCell><Notes item={item} /></TableCell>
    </TableRow>
  );
}

function NoneRow({ range }: { range: NoneRange }) {
  const { t } = useTranslation();
  const rejected = range.status === "rejected";
  const status = rejected ? "rejected" : "none";
  const line = [...range.issues.map((issue) => tm(issue.message)), range.note].filter(Boolean).join(" · ");
  return (
    <TableRow data-preview={status} className={previewRow({ status })}>
      <TableCell name data-value className="font-semibold">{range.ticker ?? range.symbol ?? "—"}</TableCell>
      <TableCell><Status tone={previewTone(status)} struck={rejected}>{t(previewLabel(status))}</Status></TableCell>
      <TableCell colSpan={8} data-value className="tabular-nums">
        {t("ui.supplement.preview.range", { from: range.from ?? "—", to: range.to ?? "—" })}
      </TableCell>
      <TableCell><SourceLink source={range.source} url={range.url} /></TableCell>
      <TableCell><span title={line} className="line-clamp-2 min-w-44 text-caption text-muted-foreground">{line}</span></TableCell>
    </TableRow>
  );
}

/** ④ Each pasted row as the server judged it, and the save of the savable ones. */
export function PreviewStep({ counts, sameLabel, units, table, savable, saveLabel, saveRule, onSave, onCancel,
  checked, saving, error, saved }: {
  counts: { status: PreviewStatus | "none"; count: number }[]; sameLabel?: string; units?: string;
  table: ReactNode | null; savable: boolean; saveLabel: string; saveRule: string; onSave: () => void;
  onCancel: () => void; checked: boolean; saving: boolean; error: Error | null; saved: string | null;
}) {
  const { t } = useTranslation();
  return (
    <Card title={<StepTitle step={4}>{t("ui.supplement.preview.title")}</StepTitle>} note={units}>
      <div className="grid min-w-0 gap-2.5">
        {counts.length > 0 && (
          <div className="flex flex-wrap gap-1.5" data-preview-counts>
            {counts.map(({ status, count }) => (
              <Tag key={status} tone={previewTone(status)}>
                <span className={status === "rejected" ? "line-through" : undefined}>
                  {status === "same" && sameLabel ? sameLabel : t(previewLabel(status))}</span>
                <span className="tabular-nums">{count}</span>
              </Tag>
            ))}
          </div>
        )}
        {table ?? <p className="py-6 text-center text-body text-muted-foreground">{t("ui.supplement.preview.empty")}</p>}
        <div className="flex flex-wrap items-center gap-2 border-t pt-2.5">
          <Button size="control" disabled={!savable || saving} onClick={onSave}>
            {saving && <LoaderCircle className="motion-safe:animate-spin" />}
            {saveLabel}
          </Button>
          <Button size="control" variant="outline" disabled={!checked} onClick={onCancel}>{t("ui.cancel")}</Button>
          <span className="text-caption text-muted-foreground">{saveRule}</span>
          {error && <span role="alert" className="text-table text-destructive">{error.message}</span>}
          {saved && <span role="status" className="text-table font-medium">{saved}</span>}
        </div>
      </div>
    </Card>
  );
}

/** ④ for dividends: each row with Yahoo's amounts beside it, and the none ranges. */
export function DividendPreview({ preview, onSave, onCancel, saving, error, saved }: {
  preview: Preview | null; onSave: () => void; onCancel: () => void; saving: boolean;
  error: Error | null; saved: string | null;
}) {
  const { t } = useTranslation();
  return (
    <PreviewStep counts={preview?.valid ? previewCounts(preview.counts) : []} units={t("ui.supplement.preview.units")}
      savable={!!preview?.valid && (preview.counts.new > 0 || preview.counts.none > 0)}
      saveLabel={t("ui.supplement.preview.save", { count: preview?.counts.new ?? 0, none: preview?.counts.none ?? 0 })}
      saveRule={t("ui.supplement.preview.save_rule")} onSave={onSave} onCancel={onCancel} checked={!!preview}
      saving={saving} error={error} saved={saved}
      table={preview?.valid ? (
        <Table label={t("ui.supplement.preview.title")}>
          <TableHeader>
            <TableRow>
              <TableHead name>{t("ui.supplement.col.ticker")}</TableHead>
              <TableHead>{t("ui.supplement.col.status")}</TableHead>
              <TableHead>{t("ui.supplement.col.ex_date")}</TableHead>
              <TableHead numeric>{t("ui.supplement.col.amount")}</TableHead>
              <TableHead>{t("ui.supplement.col.currency")}</TableHead>
              <TableHead numeric>{t("ui.supplement.col.adjusted")}</TableHead>
              <TableHead numeric>{t("ui.supplement.col.yahoo_same")}</TableHead>
              <TableHead className="whitespace-nowrap">{t("ui.supplement.col.yahoo_nearby")}</TableHead>
              <TableHead>{t("ui.supplement.col.kind")}</TableHead>
              <TableHead className="whitespace-nowrap">{t("ui.supplement.col.pay_date")}</TableHead>
              <TableHead>{t("ui.supplement.col.source")}</TableHead>
              <TableHead>{t("ui.supplement.col.note")}</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {preview.items.map((item) => <ItemRow key={`d${item.index}`} item={item} />)}
            {preview.none.map((range) => <NoneRow key={`n${range.index}`} range={range} />)}
          </TableBody>
        </Table>
      ) : null} />
  );
}
