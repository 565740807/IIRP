/**
 * Where a problem of a pasted JSON answer is in the box, in lines from 1. The server names the
 * item and the field, and counts the line of a syntax error from the start of the JSON itself;
 * a reader looks for both in the text as pasted, with its blank lines and ``` fence. Only for
 * pointing at a line: what is wrong is the server's to say.
 */
import { decodeMessage } from "@/i18n";

export type PastedIssue = { index?: number | null; field?: string | null; message: unknown };
export type PlacedIssue = PastedIssue & { line: number | null };

/** The first character of the JSON: the server leaves out the blanks and the fence before it. */
function start(text: string) {
  const blank = text.length - text.trimStart().length;
  const fence = /^```[a-zA-Z]*\s*\n\s*/.exec(text.slice(blank));
  return blank + (fence && text.trimEnd().endsWith("```") ? fence[0].length : 0);
}

const lines = (text: string) => text.split("\n").length - 1;

/**
 * The line of every key and item, by its path: "events[2].context[1].url", items counted from 1
 * as the server counts them. It reads as far as the text makes sense.
 */
export function pastedPlaces(text: string) {
  const places = new Map<string, number>();
  const open: { path: string; list: boolean; next: number; key: string | null }[] = [];
  const from = start(text);
  let line = lines(text.slice(0, from)) + 1;
  // The path of the value that begins here, marked once.
  const enter = () => {
    const parent = open.at(-1);
    if (!parent) return "";
    if (parent.list) {
      const path = `${parent.path}[${parent.next}]`;
      places.set(path, line);
      return path;
    }
    return [parent.path, parent.key].filter(Boolean).join(".");
  };
  for (let at = from; at < text.length; at++) {
    const letter = text[at];
    if (letter === "\n") line += 1;
    else if (letter === "{" || letter === "[")
      open.push({ path: enter(), list: letter === "[", next: 1, key: null });
    else if (letter === "}" || letter === "]") open.pop();
    else if (letter === ",") {
      const parent = open.at(-1);
      if (parent?.list) parent.next += 1;
      else if (parent) parent.key = null;
    } else if (letter === '"') {
      const first = line;
      let end = at + 1;
      for (; end < text.length && text[end] !== '"'; end++) {
        if (text[end] === "\\") end += 1;
        if (text[end] === "\n") line += 1;
      }
      const parent = open.at(-1);
      if (parent && !parent.list && parent.key === null) {
        parent.key = text.slice(at + 1, end);
        places.set([parent.path, parent.key].filter(Boolean).join("."), first);
      }
      at = end;
    }
  }
  return places;
}

/** Python's reasons for refusing JSON, as the texts of ours that say them. */
const REASONS: [RegExp, string][] = [
  [/^Expecting value/, "value"], [/^Expecting ',' /, "comma"], [/^Expecting ':' /, "colon"],
  [/^Expecting property name/, "name"], [/^Illegal trailing comma/, "trailing"],
  [/^Extra data/, "extra"], [/^Unterminated string/, "string"], [/^Invalid \\/, "escape"],
  [/^Invalid control character/, "control"],
];

function syntaxError(text: string, message: unknown) {
  const found = decodeMessage(message);
  if (found?.code !== "events.input.invalid_json") return null;
  const { line, column, reason } = found.params as { line: number; column: number; reason: string };
  const from = start(text);
  if (!/[[{]/.test(text[from] ?? ""))
    return { line: null, message: { code: "ui.ai.json.none", params: {} } };
  const known = REASONS.find(([pattern]) => pattern.test(reason))?.[1];
  return {
    line: line + lines(text.slice(0, from)),
    message: { code: "ui.ai.json.invalid", params: {
      column, reason: known ? { code: `ui.ai.json.${known}`, params: {} } : reason,
    } },
  };
}

/**
 * The issues with their lines. ``list``: the key that holds the items, when the text is an object;
 * a bare list is read as the items themselves. An unknown place has no line.
 */
export function placeIssues(text: string, issues: readonly PastedIssue[], list = "events"): PlacedIssue[] {
  if (!issues.length) return [];
  const places = pastedPlaces(text);
  return issues.map((issue) => {
    const syntax = syntaxError(text, issue.message);
    if (syntax) return { ...issue, ...syntax };
    const { index, field } = issue;
    const items = index ? [`${list}[${index}]`, `[${index}]`] : [];
    const paths = [...(field ? items.map((item) => `${item}.${field}`) : []), ...items,
      ...(field && !index ? [field] : [])];
    return { ...issue, line: paths.map((path) => places.get(path)).find((line) => line) ?? null };
  });
}
