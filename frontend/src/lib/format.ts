import i18n, { locale } from "@/i18n";
import { dateFormat, numberFormat } from "@/lib/intl";

/**
 * Display formatting in the current language. These only format numbers the
 * backend computed; no financial calculation happens here.
 */
const ET = "America/New_York";
const MINUS = "−";
const ET_YEAR = new Intl.DateTimeFormat("en-US", { year: "numeric", timeZone: ET });

function toNumber(value: unknown): number | null {
  if (value === null || value === undefined || value === "") return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

/** Intl locale of a language code, or of the current language. */
function intl(language?: string) {
  return language ? (language === "zh" ? "zh-CN" : "en-US") : locale();
}

/** Round display precision before choosing notation or a sign; Intl uses decimal half-up. */
function rounded(value: number, digits: number) {
  return Number(numberFormat("en-US", { useGrouping: false, maximumFractionDigits: digits }).format(value));
}

export function formatNumber(value: unknown, digits = 2, language?: string) {
  const n = toNumber(value);
  return n === null ? "—" : (n < 0 && rounded(Math.abs(n), digits) !== 0 ? MINUS : "") + numberFormat(intl(language), { maximumFractionDigits: digits }).format(Math.abs(n));
}

/** A number with exactly ``digits`` decimals, for columns that line up: 8 → "8.0". */
export function formatFixed(value: unknown, digits = 1) {
  const n = toNumber(value);
  if (n === null) return "—";
  const text = numberFormat(locale(), { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(Math.abs(n));
  return (n < 0 && rounded(Math.abs(n), digits) !== 0 ? MINUS : "") + text;
}

/** A ratio from the server (0.31) as a percent with fixed decimals: "31.0%". */
export function formatRatio(value: unknown, digits = 1) {
  const n = toNumber(value);
  return n === null ? "—" : `${formatFixed(n * 100, digits)}%`;
}

/** 20,678,630 → "20.68M" (en) / "2067.86万" (zh); small counts stay exact. */
export function formatCompact(value: unknown) {
  const n = toNumber(value);
  if (n === null) return "—";
  if (Math.abs(n) < 10_000) return formatNumber(n, 0);
  return (n < 0 ? MINUS : "") + numberFormat(locale(), { notation: "compact", maximumFractionDigits: 2 }).format(Math.abs(n));
}

/** Compact money uses three significant digits; prose and ranges can trim trailing zeros. */
export function formatMoney(value: unknown, { signed = false, currency, language, trimZeros = false }: { signed?: boolean; currency?: string | null; language?: string; trimZeros?: boolean } = {}) {
  const n = toNumber(value);
  if (n === null) return "—";
  const absolute = Math.abs(n);
  // Rounded thresholds choose the format; only the formatter rounds the input.
  const notationValue = rounded(absolute, absolute >= 100 ? 0 : 2);
  const options: Intl.NumberFormatOptions = {
    style: "currency", currency: currency || "USD", currencyDisplay: "narrowSymbol",
  };
  let text: string;
  // Chinese ten-million amounts retain integer ten-thousands with grouping.
  if (intl(language).startsWith("zh") && rounded(absolute / 10_000, 0) >= 1_000 && rounded(absolute / 10_000, 0) < 10_000) {
    const unit = numberFormat(intl(language), { notation: "compact" }).formatToParts(10_000).find(part => part.type === "compact")!.value;
    text = numberFormat(intl(language), { ...options, minimumFractionDigits: 0, maximumFractionDigits: 0 }).format(absolute / 10_000) + unit;
  } else {
    text = numberFormat(intl(language), {
      ...options,
      ...(notationValue >= 10_000
        ? { notation: "compact", minimumSignificantDigits: trimZeros ? 1 : 3, maximumSignificantDigits: 3 }
        : { maximumFractionDigits: notationValue >= 100 ? 0 : 2 }),
    }).format(absolute);
  }
  return (notationValue === 0 ? "" : n < 0 ? MINUS : signed ? "+" : "") + text;
}

/** Percent already in percent units (quotes): 0.58 → "+0.58%". Always signed. */
export function formatSignedPercent(value: unknown) {
  const n = toNumber(value);
  if (n === null) return "—";
  const text = numberFormat(locale(), { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(Math.abs(n));
  return `${rounded(Math.abs(n), 2) === 0 ? "" : n > 0 ? "+" : MINUS}${text}%`;
}

export function formatSigned(value: unknown, digits = 2) {
  const n = toNumber(value);
  if (n === null) return "—";
  const text = numberFormat(locale(), { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(Math.abs(n));
  return `${rounded(Math.abs(n), digits) === 0 ? "" : n > 0 ? "+" : MINUS}${text}`;
}

/** Within half a year of now, so a month and a day name one date, also across New Year. */
function isRecent(instant: Date) {
  return Math.abs(Date.now() - instant.getTime()) < 184 * 86_400_000;
}

/**
 * Calendar date; numeric only in tables and dense facts. No date shift. A date of another
 * year names it; ``recent`` (columns sized for a month and a day) does so only from half a
 * year away.
 */
export function formatDay(value: string | null | undefined, { year, numeric = false, recent = false }: { year?: boolean; numeric?: boolean; recent?: boolean } = {}) {
  if (!value || !/^\d{4}-\d{2}-\d{2}/.test(value)) return value ?? "—";
  const [y, m, d] = value.slice(0, 10).split("-").map(Number);
  const date = new Date(Date.UTC(y, m - 1, d));
  const currentYear = Number(ET_YEAR.format(new Date()));
  const showYear = year ?? (y !== currentYear && !(recent && isRecent(date)));
  return dateFormat(locale(), {
    month: numeric ? "numeric" : "short", day: "numeric", ...(showYear ? { year: "numeric" } : {}), timeZone: "UTC",
  }).format(date);
}

/** Prose endpoints for a two-date range. */
export function formatDayRange(days: readonly string[]) {
  if (!days.length) return "—";
  if (days.length === 1 || days[0] === days[days.length - 1]) return formatDay(days[0]);
  return `${formatDay(days[0])} – ${formatDay(days[days.length - 1])}`;
}

/** An instant in US Eastern time with the zone named: "Oct 6, 8:53 PM ET"; ``recent`` as in formatDay. */
export function formatEt(value: string | null | undefined, { date = true, zone = true, numeric = false, time: withTime = true, recent = false }: { date?: boolean; zone?: boolean; numeric?: boolean; time?: boolean; recent?: boolean } = {}) {
  if (!value) return "—";
  const instant = new Date(value);
  if (Number.isNaN(instant.getTime())) return value;
  const year = ET_YEAR.format(instant) !== ET_YEAR.format(new Date())
    && !(recent && isRecent(instant));
  const day = date ? dateFormat(locale(), {
    month: numeric ? "numeric" : "short", day: "numeric", ...(year ? { year: "numeric" } : {}), timeZone: ET,
  }).format(instant) : "";
  const time = dateFormat(locale(), {
    hour: numeric ? "2-digit" : "numeric", minute: "2-digit", hour12: numeric ? false : i18n.language !== "zh", timeZone: ET,
  }).format(instant);
  if (!withTime) return day;
  const text = day ? `${day} ${time}` : time;
  return zone ? `${text} ${i18n.t("ui.time.et")}` : text;
}

/** When SEC accepted a filing; a fact known only by its filing date shows that date alone. */
export function formatAccepted(value: string | null | undefined, basis?: string | null, options: { numeric?: boolean } = {}) {
  return formatEt(value, { ...options, time: basis !== "filing_date" });
}

/** The same instant in the reader's own time zone, for tooltips. */
export function formatLocal(value: string | null | undefined) {
  if (!value) return "—";
  const instant = new Date(value);
  if (Number.isNaN(instant.getTime())) return value;
  return new Intl.DateTimeFormat(locale(), { dateStyle: "medium", timeStyle: "short" }).format(instant);
}

/** "3 min ago" relative to now; used next to update times. */
export function formatAgo(value: string | null | undefined, now = Date.now()) {
  if (!value) return "—";
  const seconds = Math.round((new Date(value).getTime() - now) / 1000);
  if (!Number.isFinite(seconds)) return "—";
  const format = new Intl.RelativeTimeFormat(locale(), { numeric: "auto" });
  const abs = Math.abs(seconds);
  if (abs < 60) return format.format(Math.round(seconds), "second");
  if (abs < 3600) return format.format(Math.round(seconds / 60), "minute");
  if (abs < 86400) return format.format(Math.round(seconds / 3600), "hour");
  return format.format(Math.round(seconds / 86400), "day");
}

/** A ratio from the server (0.0123) as a signed percent: "+1.23%". */
export function formatSignedRatio(value: unknown, digits = 1) {
  const n = toNumber(value);
  if (n === null) return "—";
  const text = numberFormat(locale(), { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(Math.abs(n * 100));
  const zero = Number(text.replace(/[^0-9]/g, "")) === 0;
  return `${zero ? "" : n > 0 ? "+" : n < 0 ? MINUS : ""}${text}%`;
}

/** Text color class of a signed value: the up or down color of the display settings. */
export function directionClass(value: unknown) {
  const n = toNumber(value);
  return n === null || n === 0 ? "" : n > 0 ? "text-up" : "text-down";
}

/** A per-share price with two decimals, or four below one currency unit. */
export function formatPrice(value: unknown, currency?: string | null, language?: string) {
  const n = toNumber(value);
  if (n === null) return "—";
  const absolute = rounded(Math.abs(n), Math.abs(n) > 0 && Math.abs(n) < 1 ? 4 : 2);
  const digits = absolute > 0 && absolute < 1 ? 4 : 2;
  return (n < 0 && absolute !== 0 ? MINUS : "") + numberFormat(intl(language), {
    style: "currency", currency: currency || "USD", currencyDisplay: "narrowSymbol",
    minimumFractionDigits: digits, maximumFractionDigits: digits,
  }).format(absolute);
}
