import { locale } from "@/i18n";
import { formatDay } from "@/lib/format";
import { dateFormat } from "@/lib/intl";

const DAY = /^\d{4}-\d{2}-\d{2}$/;
// Sessions in view up to which single days are named, and the sessions of a month and a quarter.
const BY_DAY = 31;
const MONTH = 21;
const QUARTER = 63;
const QUARTERS = ["01", "04", "07", "10"];
// Room one label takes along the axis, in pixels.
const LABEL = 40;
// About this many labels along an axis of offsets.
const OFFSET_LABELS = 8;

/** What the labels of ``shown`` sessions over ``width`` pixels name: the finest that all fit. */
function step(shown: number, width: number) {
  if (shown <= BY_DAY) return "day";
  if ((shown / MONTH) * LABEL <= width) return "month";
  return (shown / QUARTER) * LABEL <= width ? "quarter" : "year";
}

/** Whether an axis of ``dates`` names the session at ``index``: a period's first, or each fifth. */
export function dayTick(dates: readonly string[], index: number, shown: number, width: number) {
  const by = step(shown, width);
  if (by === "day") return index % 5 === 2 || dates.length <= 5;
  const [day, before] = [dates[index], dates[index - 1]];
  if (!day || !before) return false;
  if (by === "year") return day.slice(0, 4) !== before.slice(0, 4);
  return day.slice(0, 7) !== before.slice(0, 7)
    && (by === "month" || QUARTERS.includes(day.slice(5, 7)));
}

/** The name of a session dayTick picked: the day, its month, or its year in January. */
export function dayTickText(day: string, shown: number) {
  if (shown <= BY_DAY) return formatDay(day, { numeric: true, year: false });
  if (day.slice(5, 7) === "01") return day.slice(0, 4);
  return dateFormat(locale(), { month: "short", timeZone: "UTC" }).format(new Date(`${day}T00:00:00Z`));
}

/** The sessions between the first and the last of ``days``: an axis of month ends has far fewer
 * points than the time it covers. */
export function sessionsAcross(days: readonly string[]) {
  const span = Date.parse(days.at(-1) ?? "") - Date.parse(days[0] ?? "");
  return Number.isNaN(span) ? days.length : Math.max(days.length, Math.round(span / 86_400_000 / 7 * 5));
}

/** The step between the named offsets of an axis such as -10 … 60. */
export function offsetStep(count: number) {
  const raw = count / OFFSET_LABELS;
  return [1, 2, 5, 10, 20, 50, 100, 200, 500].find((step) => raw <= step) ?? 1000;
}

/** The positions named among ``count`` days that are each named by their day: the first, the last
 * and as many as fit evenly between them, at most seven. */
export function spreadDays(count: number, width: number) {
  const last = count - 1, named = Math.min(count, 7, Math.max(2, Math.floor(width / (LABEL * 1.5)) + 1));
  return new Set(Array.from({ length: named }, (_, at) => named < 2 ? 0 : Math.round(at * last / (named - 1))));
}

/** Which positions of any axis are named, and how: sessions by date, offsets by whole steps. */
export function axisTicks(x: readonly (string | number)[], width: () => number) {
  const labels = x.map(String);
  const days = labels.every((label) => DAY.test(label));
  const offsets = !days && labels.every((label) => Number.isInteger(Number(label)));
  const every = offsetStep(labels.length);
  const shown = days ? sessionsAcross(labels) : labels.length;
  return {
    interval: days ? (index: number) => shown <= BY_DAY ? spreadDays(labels.length, width()).has(index)
        : dayTick(labels, index, shown, width())
      : offsets ? (index: number) => Number(labels[index]) % every === 0 : "auto" as const,
    formatter: (label: string) => days ? dayTickText(label, shown)
      : label.replace(/^-/, "−"),
  };
}
