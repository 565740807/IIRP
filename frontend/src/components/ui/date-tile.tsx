import { useTranslation } from "react-i18next";
import { locale } from "@/i18n";
import { dateFormat } from "@/lib/intl";
import { cn } from "@/lib/utils";

/** A day ("YYYY-MM-DD") as a small sheet of a calendar, the month over the day, at the start of a
 * row that tells of it. The language is the page's; a screen reader hears the whole date. */
export function DateTile({ day, className }: { day: string; className?: string }) {
  useTranslation();
  const date = new Date(`${day}T00:00:00Z`);
  const part = (options: Intl.DateTimeFormatOptions) =>
    dateFormat(locale(), { ...options, timeZone: "UTC" }).format(date);
  return (
    <time dateTime={day} aria-label={part({ month: "long", day: "numeric", weekday: "long" })} data-slot="date-tile"
      className={cn("grid w-11 shrink-0 justify-items-center rounded-control bg-popover py-1 leading-tight shadow-xs", className)}>
      <span aria-hidden className="text-caption text-muted-foreground">{part({ month: "short" })}</span>
      <span aria-hidden className="text-body font-semibold tabular-nums">{date.getUTCDate()}</span>
    </time>
  );
}
