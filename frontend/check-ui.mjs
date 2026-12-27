/**
 * Fails on controls, sizes, colors, cards and breakpoints written by hand in a page instead of
 * taken from the components (components/ui) and the page skeletons (components/layout); which
 * one to use is in docs/UI.zh-CN.md. The component catalog, never built for the app, is left out. Run with the other node tests (tests/checkUi.test.mjs).
 *
 *     node check-ui.mjs                    what is new, and what the known counts still allow
 *     node check-ui.mjs src/pages/Home.tsx every place left in a file or folder
 *     node check-ui.mjs --update           lower the known counts to what is left
 *     node check-ui.mjs --accept <path>    record a file's counts as they are (code that moved)
 *
 * What was there before the check is counted per file and rule in check-ui.json (an optional
 * module keeps its own beside its code); a count may only go down. A line that is right as it is
 * says why in a comment on it, just above it or just above its element: `ui-ok: <reason>`.
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import ts from "typescript";

const ROOT = path.dirname(fileURLToPath(import.meta.url));
const KNOWN = "check-ui.json";
const SKIP = /^src\/(components\/ui|catalog)\/|\/(generated|e2e|tests)\/|\.d\.ts$/;

export const RULES = {
  button: "a bare <button>: use Button, IconButton (an icon alone), Segmented (one of a few) or "
    + "Chip (a filter)",
  input: "a bare <input>: use Input, DraftInput (a number or date read while typing), Checkbox or "
    + "Switch, inside Field when it has a name",
  select: "a bare <select>: use Select, or Segmented for a few short choices",
  textarea: "a bare <textarea>: use Textarea",
  table: "a bare <table>: use DataList (rows to sort, choose or scroll) or Table (a small one)",
  size: "a font size of its own: use the named sizes (text-caption is the smallest, text-table, text-body, text-block)",
  radius: "a corner radius of its own: use the named ones (rounded-control, rounded-block, rounded-md)",
  color: "a color of its own: use the named colors (text-muted-foreground, bg-muted, text-up), "
    + "or lib/colors for a chart",
  time: "an animation time of its own: use the named times (duration-pop ease-settle, or moving() of lib/motion)",
  card: "a card put together by hand (rounded, border, bg-card): use Card",
  breakpoint: "a breakpoint of its own: the page skeletons (components/layout) and the blocks "
    + "decide by the room they have",
  has: "a `:has()` that asks whether something is filled (`:not(:empty)`), or one on `body`: with it in the "
    + "stylesheet the whole page is styled anew for each element added; set a class or an attribute instead "
    + "(lib/bodyMark)",
  reason: "`ui-ok:` without a reason: say why this one is right",
};

/** Where the colors themselves are kept. */
const PALETTES = /^src\/lib\/(colors|chartTheme)\.ts$/;
const CONTROLS = new Set(["button", "input", "select", "textarea", "table"]);
/** What may look like a card and is not one: a control's frame, a mark within a line. */
const NOT_CARDS = new Set([...CONTROLS, "label", "span", "kbd", "Button", "IconButton", "Input",
  "DraftInput", "Select", "Textarea", "Toggle", "ToggleGroup", "ToggleGroupItem", "Chip"]);
const SHADES = "slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan"
  + "|sky|blue|indigo|violet|purple|fuchsia|pink|rose";
const TINTED = "bg|text|border(?:-[xytrblse])?|ring|ring-offset|outline|fill|stroke|from|via|to"
  + "|shadow|divide|decoration|accent|caret|placeholder";
const FUNCTION_COLOR = /(?<![a-zA-Z-])(?:rgba?|hsla?|hwb|oklch|oklab)\(\s*[\d.]/;
const LONG_HEX = /(?<![\w&-])#(?:[0-9a-f]{8}|[0-9a-f]{6})(?![\w-])/i;
const SHORT_HEX = /(?:^|(?<!url)[(,:[]\s*)#[0-9a-f]{3,4}(?![\w-])/i;
const COLORS = new RegExp([FUNCTION_COLOR, LONG_HEX, SHORT_HEX].map((at) => at.source).join("|"), "gi");
const NAMED = new RegExp(`^(?:${TINTED})-(?:(?:${SHADES})-\\d{2,3}|white|black)$`);
const MEDIA = /\((?:(?:min|max)-)?(?:width|height)\s*[:<>=]/;
const WIDTH_VARIANT = new RegExp("^(?:(?:min-|max-)?(?:sm|md|lg|xl|2xl)|(?:min|max)-\\[.*|@.+"
  + "|\\[@(?:media|container).*(?:width|height).*|page-(?:mid|wide|roomy|huge))$");
/** Where `#abc` names a place in the page, not a color. */
const PLACES = /^(href|to|id|htmlFor|key|aria-\w+|data-[\w-]+)$/;
const LOOKUPS = /(querySelector(All)?|closest|matches|navigate|locator)$/;

/** What a style attribute sets by hand. */
const STYLES = { fontSize: "size", borderRadius: "radius", transitionDuration: "time", animationDuration: "time" };

/** ``a:b:utility`` as its variants and the utility; a colon inside brackets does not split. */
function classOf(token) {
  const parts = [""];
  let depth = 0;
  for (const letter of token) {
    if ("[(".includes(letter)) depth += 1;
    if ("])".includes(letter)) depth -= 1;
    if (letter === ":" && depth === 0) parts.push("");
    else parts[parts.length - 1] += letter;
  }
  const utility = parts.pop().replace(/^!|!$/g, "");
  return { variants: parts, utility };
}

/** The rules one class breaks. A value taken from a variable is a named one. */
function brokenBy(token) {
  const { variants, utility } = classOf(token);
  const plain = utility.replace(/\/(\d+|\[[^\]]*\])$/, "");
  const rules = [];
  if (utility && variants.some((at) => WIDTH_VARIANT.test(at))) rules.push("breakpoint");
  if (utility && variants.some((at) => /has-\[.*:not\(:empty\)|\bbody:has\(/.test(at))) rules.push("has");
  const own = !utility.includes("var(");
  if (own && /^(text-\[(length:)?(\.?\d|calc|clamp|min|max)|\[font-size:)/.test(utility)) rules.push("size");
  if (own && /^(rounded(-[a-z]{1,2})?-\[(?!inherit)|\[border-radius:)/.test(utility)) rules.push("radius");
  if (/^((duration|delay)-\[(?!var\()|(animate-)?\[.*\dm?s(?![a-z]))/.test(utility)) rules.push("time");
  if (NAMED.test(plain) || (utility.includes("[") && utility.match(COLORS))) rules.push("color");
  return rules;
}

/** The text between a string's quotes, as written (so places in it are places in the file). */
function written(node, file) {
  if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node) || ts.isTemplateTail(node))
    return file.text.slice(node.getStart(file) + 1, node.end - 1);
  if (ts.isTemplateHead(node) || ts.isTemplateMiddle(node))
    return file.text.slice(node.getStart(file) + 1, node.end - 2);
  return null;
}

function each(node, visit) {
  visit(node);
  ts.forEachChild(node, (child) => each(child, visit));
}

function above(node, test) {
  let at = node.parent;
  while (at && !test(at)) at = at.parent;
  return at;
}
const isTag = (node) => ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node);
const tagOf = (node) => node.tagName.getText().replace(/^(m|motion)\./, "");
const attribute = (tag, name) => tag.attributes.properties.find((at) =>
  ts.isJsxAttribute(at) && at.name.getText() === name);

/** Every place in one file that breaks a rule: { file, line, rule, text } (the class, or the line). */
export function placesIn(name, text) {
  const file = ts.createSourceFile(name, text, ts.ScriptTarget.Latest, true,
    name.endsWith(".tsx") ? ts.ScriptKind.TSX : ts.ScriptKind.TS);
  const lines = text.split("\n");
  const found = [];
  const lineAt = (position) => file.getLineAndCharacterOfPosition(position).line;

  const reasonOn = (line) => /ui-ok:(.*)$/.exec(lines[line] ?? "")?.[1].replace(/\*\/.*$/, "");
  const excused = (line) => {
    if (/[\p{L}]/u.test(reasonOn(line) ?? "")) return true;
    for (let at = line - 1; /^\s*(\/\/|\/?\*|\{\/\*)/.test(lines[at] ?? ""); at -= 1)
      if (/[\p{L}]/u.test(reasonOn(at) ?? "")) return true;
    return false;
  };
  const report = (rule, node, position = node.getStart(file), word = "") => {
    const line = lineAt(position);
    // The element whose attribute this is; what stands between two tags is no part of either.
    const tag = isTag(node) ? node
      : above(node, (at) => isTag(at) || (ts.isJsxExpression(at) && !ts.isJsxAttribute(at.parent)));
    if (excused(line) || (tag && isTag(tag) && excused(lineAt(tag.getStart(file))))) return;
    found.push({ file: name, line: line + 1, rule, text: word || lines[line].trim() });
  };

  const constants = new Map();
  each(file, (node) => {
    if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && node.initializer
      && !ts.isFunctionLike(node.initializer)) constants.set(node.name.text, node.initializer);
  });
  /** The classes an element always or sometimes has, through constants of the same file. */
  const classes = (node, seen = new Set()) => {
    const all = [];
    each(node, (at) => {
      const own = written(at, file);
      if (own !== null) all.push(...own.split(/\s+/));
      const from = ts.isIdentifier(at) && !seen.has(at.text) && constants.get(at.text);
      if (from) all.push(...classes(from, new Set([...seen, at.text])));
    });
    return all;
  };
  const isCard = (all) => {
    const one = (pattern) => all.some((at) => pattern.test(at));
    return all.includes("panel") || (one(/^rounded(-(?!full|none).+)?$/) && one(/^border(-\d|-\[\d.*)?$/)
      && one(/^bg-card(\/.+)?$/) && !one(/^inline(-|$)/));
  };

  const strings = (node, own) => {
    if (ts.isImportDeclaration(node.parent) || ts.isExportDeclaration(node.parent)) return;
    const start = node.getStart(file) + 1;
    const rest = [];
    for (const { 0: token, index } of own.matchAll(/\S+/g)) {
      const rules = brokenBy(token);
      for (const rule of rules) report(rule, node, start + index, token);
      if (!rules.length) rest.push(token);
    }
    const left = rest.join(" ");
    if (MEDIA.test(left)) report("breakpoint", node);
    const holder = above(node, (at) => ts.isJsxAttribute(at) || ts.isCallExpression(at) || ts.isStatement(at));
    const place = holder && (ts.isJsxAttribute(holder) ? PLACES.test(holder.name.getText())
      : ts.isCallExpression(holder) && LOOKUPS.test(holder.expression.getText()));
    if (!place) for (const _ of left.matchAll(COLORS)) report("color", node);
  };

  each(file, (node) => {
    if (isTag(node)) {
      const tag = tagOf(node);
      const hidden = tag === "input" && /^["']hidden["']$/.test(attribute(node, "type")?.initializer?.getText() ?? "");
      if (CONTROLS.has(tag) && !hidden) report(tag, node);
      const given = attribute(node, "className")?.initializer;
      if (given && !NOT_CARDS.has(tag) && isCard(classes(given))) report("card", node, given.getStart(file));
    }
    if (ts.isCallExpression(node) && /^(React\.)?createElement$/.test(node.expression.getText())
      && node.arguments[0] && ts.isStringLiteral(node.arguments[0]) && CONTROLS.has(node.arguments[0].text))
      report(node.arguments[0].text, node);
    if (ts.isPropertyAssignment(node)) {
      const literal = ts.isNumericLiteral(node.initializer) || (ts.isStringLiteral(node.initializer)
        && /\d/.test(node.initializer.text) && !node.initializer.text.includes("var("));
      const zero = ts.isNumericLiteral(node.initializer) && Number(node.initializer.text) === 0;
      const holder = above(node, ts.isJsxAttribute)?.name.getText() ?? "";
      const name = node.name.getText();
      const rule = holder === "style" ? STYLES[name]
        : name === "duration" && /^(transition|animate|exit|initial|variants)$/.test(holder) ? "time" : null;
      if (rule && literal && !zero) report(rule, node);
    }
    const own = written(node, file);
    if (own !== null) strings(node, own);
  });
  lines.forEach((line, at) => {
    if (/(\/\/|\*).*ui-ok:/.test(line) && !/[\p{L}]/u.test(reasonOn(at)))
      found.push({ file: name, line: at + 1, rule: "reason", text: line.trim() });
  });
  return found.filter(({ file: at, rule }) => !(rule === "color" && PALETTES.test(at))
    && !(rule === "breakpoint" && at.startsWith("src/components/layout/")));
}

const sorted = (names) => [...names].sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));

function filesUnder(root, folder, wanted) {
  const all = fs.readdirSync(path.join(root, folder), { recursive: true, withFileTypes: true });
  return sorted(all.filter((at) => at.isFile() && wanted(at.name))
    .map((at) => path.relative(root, path.join(at.parentPath, at.name)).split(path.sep).join("/")));
}

/** Every place under src that breaks a rule, whether it is known or new. */
export function problems(root = ROOT) {
  return filesUnder(root, "src", (name) => /\.tsx?$/.test(name)).filter((name) => !SKIP.test(name))
    .flatMap((name) => placesIn(name, fs.readFileSync(path.join(root, name), "utf8")));
}

/** { file: { rule: count } } of the places found. */
export function counts(found) {
  const all = {};
  for (const { file, rule } of found) {
    all[file] ??= {};
    all[file][rule] = (all[file][rule] ?? 0) + 1;
  }
  return all;
}

/** The known counts, and the check-ui.json that holds each file's. */
export function readKnown(root = ROOT) {
  const known = {};
  const home = {};
  const books = [KNOWN, ...filesUnder(root, "src", (name) => name === KNOWN)]
    .filter((book) => fs.existsSync(path.join(root, book)));
  for (const book of books) {
    for (const [file, rules] of Object.entries(JSON.parse(fs.readFileSync(path.join(root, book), "utf8")))) {
      if (home[file]) throw new Error(`${file} is in both ${home[file]} and ${book}`);
      known[file] = rules;
      home[file] = book;
    }
  }
  return { known, home, books };
}

/** What broke a rule more often than known (``more``), and what is known of but gone (``fewer``). */
export function compare(now, known) {
  const more = [];
  const fewer = [];
  for (const file of sorted(new Set([...Object.keys(now), ...Object.keys(known)])))
    for (const rule of sorted(new Set([...Object.keys(now[file] ?? {}), ...Object.keys(known[file] ?? {})]))) {
      const count = now[file]?.[rule] ?? 0;
      const before = rule === "reason" ? 0 : known[file]?.[rule] ?? 0;
      if (count > before) more.push({ file, rule, count, before });
      if (count < before) fewer.push({ file, rule, count, before });
    }
  return { more, fewer };
}

/** The known counts lowered to ``now``; those of the ``accepted`` files (or folders) set to it. */
export function settle(now, known, accepted = []) {
  const taken = (file) => accepted.some((at) => file === at || file.startsWith(`${at}/`));
  const next = {};
  for (const file of new Set([...Object.keys(known), ...Object.keys(now).filter(taken)])) {
    for (const [rule, count] of Object.entries(now[file] ?? {})) {
      const kept = taken(file) ? count : Math.min(count, known[file]?.[rule] ?? 0);
      if (kept && rule !== "reason") next[file] = { ...next[file], [rule]: kept };
    }
  }
  return next;
}

/** Writes each file's counts where they were; a new one goes to the nearest check-ui.json, for
 * an optional module its own. */
export function writeKnown(next, { home, books }, root = ROOT) {
  const place = (file) => {
    if (home[file]) return home[file];
    for (let folder = path.posix.dirname(file); folder !== "."; folder = path.posix.dirname(folder)) {
      const book = `${folder}/${KNOWN}`;
      if (books.includes(book) || /^src\/features\/[^/]+$/.test(folder)) return book;
    }
    return KNOWN;
  };
  const filled = Object.fromEntries(books.map((book) => [book, {}]));
  for (const file of sorted(Object.keys(next))) {
    const rules = Object.fromEntries(sorted(Object.keys(next[file])).map((rule) => [rule, next[file][rule]]));
    (filled[place(file)] ??= {})[file] = rules;
  }
  for (const [book, files] of Object.entries(filled)) {
    if (book !== KNOWN && !Object.keys(files).length) fs.rmSync(path.join(root, book), { force: true });
    else fs.writeFileSync(path.join(root, book), `${JSON.stringify(files, null, 2)}\n`);
  }
}

/** What to say about each count that grew: the rule, what to use, and every place it may be. */
export function explain(more, found) {
  return more.map(({ file, rule, count, before }) => {
    const places = found.filter((at) => at.file === file && at.rule === rule);
    return `${file} ${rule}: ${count}, ${before ? `${before} known` : "none known"}. ${RULES[rule]}\n`
      + places.map(({ line, text }) => `    ${file}:${line}  ${text.slice(0, 120)}`).join("\n");
  });
}

export const LOWER = "node check-ui.mjs --update";

function main(args) {
  const found = problems();
  const now = counts(found);
  const book = readKnown();
  const paths = args.filter((at) => !at.startsWith("--")).map((at) => {
    const inside = path.relative(ROOT, path.resolve(at)).split(path.sep).join("/");
    if (!fs.existsSync(path.join(ROOT, inside))) throw new Error(`no such file: ${at}`);
    return inside;
  });
  if (args.includes("--accept") && !paths.length) throw new Error("--accept needs the files that moved");
  if (args.includes("--update") || args.includes("--accept")) {
    writeKnown(settle(now, book.known, args.includes("--accept") ? paths : []), book);
    book.known = readKnown().known;
  } else if (paths.length) {
    const here = found.filter(({ file }) => paths.some((at) => file === at || file.startsWith(`${at}/`)));
    for (const { file, line, rule, text } of here) console.log(`${file}:${line} ${rule}: ${text.slice(0, 120)}`);
    console.log(`${here.length} places`);
    return;
  }
  const { more, fewer } = compare(now, book.known);
  if (fewer.length) console.log(`${fewer.length} known counts are too high now; lower them: ${LOWER}`);
  for (const problem of explain(more, found)) console.error(problem);
  console.log(`${found.length} places in ${Object.keys(now).length} files, ${more.length} counts too high`);
  process.exitCode = more.length ? 1 : 0;
}

if (import.meta.url === pathToFileURL(process.argv[1] ?? "").href) main(process.argv.slice(2));
