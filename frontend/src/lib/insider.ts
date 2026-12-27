import type { components } from "../generated/api";
import { tm } from "../i18n";

type TradeSummary = components["schemas"]["TradeSummary"];
type InsiderOwner = components["schemas"]["InsiderOwner"];

/** Buy or sell side of a row: only open-market/private purchases (P) and sales (S). */
export function side(summary: Pick<TradeSummary, "table" | "code">): "buy" | "sell" | null {
  if (summary.table !== "I") return null;
  return summary.code === "P" ? "buy" : summary.code === "S" ? "sell" : null;
}

/** The action a line leads with: a purchase or sale first, otherwise the largest row group. */
export function primarySummary(summaries: readonly TradeSummary[]): TradeSummary | undefined {
  return (
    summaries.find((summary) => side(summary) === "buy") ??
    summaries.find((summary) => side(summary) === "sell") ??
    [...summaries].sort((a, b) => b.rows - a.rows)[0]
  );
}

type TraderGroup = components["schemas"]["TraderGroup"];
type TradeRow = Pick<components["schemas"]["InsiderTransaction"],
  "id" | "table" | "code" | "security_title" | "currency" | "transaction_date" | "owner_ids" | "amount" | "shares">;

/** Of a filing's rows the one an insider's line stands for: of those it sums up the largest; null
 * when none of them came with the filing. */
export function lineTrade<T extends TradeRow>(rows: readonly T[], trader: Pick<TraderGroup, "owners" | "transaction_date" | "summary">): T | null {
  const main = primarySummary(trader.summary);
  if (!main) return null;
  const owners = trader.owners.map((owner) => owner.id).sort().join();
  const size = (row: T) => Number(row.amount ?? 0) || Number(row.shares ?? 0) / 1e9;
  return rows.filter((row) => row.transaction_date === trader.transaction_date && [...row.owner_ids].sort().join() === owners
    && (["table", "code", "security_title", "currency"] as const).every((key) => (row[key] ?? null) === (main[key] ?? null)))
    .reduce<T | null>((best, row) => !best || size(row) > size(best) ? row : best, null);
}

/** Translation key of an SEC transaction code (Form 4 General Instructions 8). */
export function codeKey(summary: Pick<TradeSummary, "table" | "code">) {
  const code = (summary.code ?? "").toUpperCase();
  return /^[A-Z]$/.test(code) ? `ui.code.${code}` : "ui.code.other";
}

const ACRONYMS = new Set([
  "CEO", "CFO", "COO", "CTO", "CIO", "CAO", "CLO", "CMO", "CHRO", "CRO", "CSO", "CCO",
  "EVP", "SVP", "VP", "GC", "LLC", "LP", "LLP", "USA", "US", "NA", "PLC",
  "II", "III", "IV", "VI", "VII", "VIII", "IX",
]);

/** Kept in capitals: a dotted abbreviation ("L.P.", "L.L.C.") or a short bracketed one ("(GP)"). */
function keepsCapitals(word: string, text: string, offset: number) {
  if (/^[a-z](\.[a-z])+\.?$/.test(word)) return true;
  const bracketed = text[offset - 1] === "(" && text[offset + word.length] === ")";
  return bracketed && /^[a-z]{2,4}$/.test(word);
}

/**
 * SEC names and officer titles often arrive in capitals ("PRESIDENT AND CEO").
 * Only an all-capital text is recased; acronyms, Roman numerals and
 * mixed-case text stay. A company name given with its ``code`` stays as it is when it
 * is one word or the code itself ("IBM").
 */
export function readableCase(text: string, code?: string | null) {
  if (!text || text !== text.toUpperCase() || !/[A-Z]{2}/.test(text)) return text;
  if (code != null && (!/\s/.test(text.trim()) || text.trim() === code)) return text;
  return text
    .toLowerCase()
    .replace(/[a-z][a-z.'&-]*/g, (word, offset: number) => {
      const upper = word.toUpperCase().replace(/[.,]$/, "");
      if (ACRONYMS.has(upper) || keepsCapitals(word, text, offset)) return word.toUpperCase();
      if (offset > 0 && ["and", "of", "the", "for", "&"].includes(word)) return word;
      return word.charAt(0).toUpperCase() + word.slice(1);
    });
}

/** "Director, President and CEO" from the roles stated in the filing. */
export function rolesText(owner: Pick<InsiderOwner, "roles">) {
  return owner.roles.map((role) => readableCase(tm(role))).join(" · ");
}

/**
 * The filer a row names first: this page's person when they are among the
 * joint filers, otherwise the first one in the filing. The rest stay in order.
 */
export function leadOwner<T extends Pick<InsiderOwner, "id">>(
  owners: readonly T[], personId?: string | null,
) {
  const lead = owners.find((owner) => owner.id === personId) ?? owners[0];
  return { lead, others: owners.filter((owner) => owner !== lead) };
}

type Row = Pick<components["schemas"]["InsiderTransaction"], "table" | "code" | "kind">;

/** "Gift (G)", "Open-market sale (S)": the SEC code in plain words plus the code. */
export function actionLabel(row: Row, t: (key: string, options?: Record<string, unknown>) => string) {
  const code = (row.code ?? "").toUpperCase();
  const name = t(codeKey(row), { defaultValue: tm(row.kind) });
  const text = /^[A-Z]$/.test(code) ? t("ui.code.with_code", { action: name, code }) : name;
  return row.table === "II" ? t("ui.feed.derivative", { action: text }) : text;
}

/** Direction of a row on the page: purchases in the up color, sales in the down color, the rest neutral. */
export function sideClass(row: Pick<TradeSummary, "table" | "code">) {
  const direction = side(row);
  return direction === "buy" ? "text-up" : direction === "sell" ? "text-down" : "";
}

const PLAIN = new Set(["P", "S", "A", "F", "G", "M", "X", "O", "C", "D", "J", "W"]);

/** Translation key of the plain-language sentence for a row (code and A/D direction). */
export function plainKey(row: Pick<components["schemas"]["InsiderTransaction"], "code" | "direction" | "shares">) {
  const code = (row.code ?? "").toUpperCase();
  const direction = row.direction === "D" ? "D" : "A";
  if (!code) return "ui.plain.holding";
  const group = ["X", "O"].includes(code) ? "M" : code;
  return PLAIN.has(group) ? `ui.plain.${group}.${direction}` : `ui.plain.other.${direction}`;
}

/** The ticker text a filing wrote, when the code shown for the company differs from it
 * (SEC's code in place of a malformed text, or no code at all); otherwise undefined. */
export function filedTicker(ticker: string | null | undefined, raw: string | null | undefined) {
  const same = (text: string | null | undefined) => (text ?? "").trim().toUpperCase().replace(/\./g, "-");
  return raw && same(raw) !== same(ticker) ? raw : undefined;
}
