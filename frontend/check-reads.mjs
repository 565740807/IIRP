/**
 * Fails on the ways of reading and writing the server that let a page show one stock's data under
 * another's name, wait forever on a read that failed, or lose what is being typed. Run with the
 * other node tests (tests/checkReads.test.mjs); `node check-reads.mjs` prints what it finds.
 *
 * The types decide what is a read (useQuery's result, also passed on or wrapped) and what is a
 * write (useMutation's), so a name never has to follow a convention. A line that is right as it
 * is says why in a comment on it or just above: `read-ok: <reason>`.
 */
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import ts from "typescript";

const ROOT = path.dirname(fileURLToPath(import.meta.url));
const SOURCE = path.join(ROOT, "src") + path.sep;
const SKIP = /[\\/](generated|e2e|tests)[\\/]|\.d\.ts$/;
const OPT_OUT = /read-ok: \S/;

export const RULES = {
  "kept-read": "placeholderData keeps the last answer whatever it was about: "
    + "name the parts that may differ with keepAcross (lib/keepRead)",
  "failure-hides-content": "a refresh that fails replaces what is shown: "
    + "show the error only without data (`x.error && !x.data`, or readFailure)",
  "unsaid-read": "the wait of this read is shown, its failure is not: it would wait forever, "
    + "or say there is nothing; show x.error",
  "unsaid-write": "nothing says that this write failed: show its error",
  "late-answer": "the reader may be elsewhere when this answer comes: check stillAt (lib/askedFrom)",
  "late-key": "this callback runs with the values of the page as it is when the answer comes: "
    + "take the key from the answer or from the variables sent",
  "late-clear": "clears what was typed while the write was on its way: clear only the text sent, "
    + "`set((now) => now === sent ? \"\" : now)`",
  "missing-sorted": "a missing value sorts as a number or text of its own, or leaves the column in "
    + "no order: return undefined (sortNumber, MISSING_LAST in lib/tableSort)",
  "same-key": "two blocks side by side with one key: React keeps the old one on screen when it "
    + "changes; name them apart (`rules-${id}`)",
  "utc-day": "the UTC day of an instant is not the reader's or the market's day: use etDay",
  "typed-number": "a number read back on every key cannot hold \"0.\" or an empty box: use DraftInput",
  "stale-search": "useSearchParams callbacks start from the rendered address and can undo a quick choice: "
    + "use useLink (lib/link) to edit the current address",
  "link-value": "a link can hold anything: check the value (choiceFrom in lib/urlChoice)",
};

const FAILURE = new Set(["error", "isError", "status", "isLoadingError", "failureReason",
  "failureCount", "isSuccess"]);
const WAIT = new Set(["isPending", "isLoading", "isInitialLoading"]);
const PLACEHOLDER = new Set(["Skeleton", "BlockSkeleton", "TableSkeleton", "LoadingState", "LoaderCircle"]);
/** What a condition asks to tell a read that failed from one still on its way. */
const ASKS = /error|fail|\bis(Pending|Loading|Fetching|Success)\b/i;
const CALLBACK = /^on(Success|Error|Settled)$/;

const has = (type, ...names) => names.every((name) => type.getProperty(name));
const within = (node, outer) => node.pos >= outer.pos && node.end <= outer.end;
const isFunction = (node) => ts.isArrowFunction(node) || ts.isFunctionExpression(node)
  || ts.isFunctionDeclaration(node) || ts.isMethodDeclaration(node);
const isPlaceholder = (node) => (ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node))
  && PLACEHOLDER.has(node.tagName.getText());
const calls = (node, name) => ts.isCallExpression(node) && node.expression.getText() === name;

function above(node, test) {
  let at = node.parent;
  while (at && !test(at)) at = at.parent;
  return at;
}

function find(node, test) {
  return test(node) ? node : ts.forEachChild(node, (child) => find(child, test));
}
const some = (node, test) => !!find(node, test);
const testOf = (branch) => ts.isIfStatement(branch) ? branch.expression : branch.condition;

function each(node, visit) {
  visit(node);
  ts.forEachChild(node, (child) => each(child, visit));
}

/** The program of tsconfig.json, with ``extra`` files (a test's samples). */
export function program(extra = []) {
  const config = ts.getParsedCommandLineOfConfigFile(path.join(ROOT, "tsconfig.json"), {},
    { ...ts.sys, onUnRecoverableConfigFileDiagnostic: (found) => { throw new Error(found.messageText); } });
  return ts.createProgram([...config.fileNames, ...extra], config.options);
}

/** Every place under src (and in ``extra``) that breaks a rule: { file, line, rule, text }. */
export function problems(built = program(), extra = []) {
  const checker = built.getTypeChecker();
  const found = [];
  for (const file of built.getSourceFiles()) {
    const own = path.normalize(file.fileName);
    if (extra.includes(own) || (own.startsWith(SOURCE) && !SKIP.test(own)))
      found.push(...ofFile(file, checker));
  }
  return found;
}

function ofFile(file, checker) {
  const lines = file.text.split("\n");
  const found = new Map();
  const report = (rule, node) => {
    const at = file.getLineAndCharacterOfPosition(node.getStart()).line;
    if (OPT_OUT.test(lines[at]) || (/^\s*(\/\/|\/?\*|\{\/\*)/.test(lines[at - 1] ?? "") && OPT_OUT.test(lines[at - 1]))) return;
    found.set(`${rule}:${at}`, { file: path.relative(ROOT, file.fileName), line: at + 1, rule, text: lines[at].trim() });
  };

  const kindOf = (node) => {
    const type = checker.getNonNullableType(checker.getTypeAtLocation(node));
    if (type.flags & ts.TypeFlags.Any) return null;
    if (has(type, "refetch", "isFetching", "error")) return "read";
    return has(type, "mutate", "isPending", "variables") ? "write" : null;
  };
  const symbolOf = (name) => ts.isShorthandPropertyAssignment(name.parent)
    ? checker.getShorthandAssignmentValueSymbol(name.parent) : checker.getSymbolAtLocation(name);
  const missing = (node) => {
    const type = checker.getTypeAtLocation(node);
    return (type.isUnion() ? type.types : [type])
      .some((part) => part.flags & (ts.TypeFlags.Null | ts.TypeFlags.Undefined));
  };

  const uses = new Map();
  each(file, (node) => {
    if (!ts.isIdentifier(node)) return;
    const symbol = symbolOf(node);
    if (symbol) uses.set(symbol, [...uses.get(symbol) ?? [], node]);
  });
  const usesOf = (name) => (uses.get(symbolOf(name)) ?? []).filter((use) => use !== name);

  /** What is taken from a read or write held in ``name``; null when it is passed on whole. */
  const taken = (name) => {
    const parts = [];
    for (const use of usesOf(name)) {
      const { parent } = use;
      if (ts.isPropertyAccessExpression(parent) && parent.expression === use) parts.push([parent.name.text, parent]);
      else if (ts.isVariableDeclaration(parent) && ts.isObjectBindingPattern(parent.name)) {
        if (parent.name.elements.some((item) => item.dotDotDotToken)) return null;
        parts.push(...parent.name.elements.map((item) => [(item.propertyName ?? item.name).getText(), item]));
      } else return null;
    }
    return parts;
  };

  /**
   * Where the missing data (``x.data`` or a constant made of it) is drawn as a wait that never ends
   * when the read fails: nothing around the placeholder, nor a return before it, asks about it.
   */
  const waits = (data) => {
    const names = (use, depth = 0) => {
      let whole = use;
      while (ts.isPropertyAccessExpression(whole.parent) || ts.isElementAccessExpression(whole.parent)
        || ts.isNonNullExpression(whole.parent) || ts.isParenthesizedExpression(whole.parent)
        || (ts.isBinaryExpression(whole.parent) && whole.parent.left === whole
          && whole.parent.operatorToken.kind === ts.SyntaxKind.QuestionQuestionToken)) whole = whole.parent;
      if (depth > 2 || !ts.isVariableDeclaration(whole.parent) || !ts.isIdentifier(whole.parent.name)) return [];
      return usesOf(whole.parent.name).flatMap((next) => [next, ...names(next, depth + 1)]);
    };
    return [data, ...names(data)].flatMap((use) => {
      const branch = above(use, (at) => ts.isConditionalExpression(at) || ts.isIfStatement(at) || ts.isStatement(at));
      if (!branch || !(ts.isConditionalExpression(branch) || ts.isIfStatement(branch))) return [];
      const test = testOf(branch);
      if (!within(use, test)) return [];
      const not = some(test, (at) => ts.isPrefixUnaryExpression(at)
        && at.operator === ts.SyntaxKind.ExclamationToken && within(use, at));
      const [then, other] = ts.isIfStatement(branch)
        ? [branch.thenStatement, branch.elseStatement] : [branch.whenTrue, branch.whenFalse];
      const without = not ? then : other;
      const waiting = without && find(without, isPlaceholder);
      if (!waiting) return [];
      // Behind a condition of its own (`fetching && ...`), it waits for something else.
      for (let at = waiting; at !== without; at = at.parent) if (ts.isConditionalExpression(at.parent)
        || (ts.isBinaryExpression(at.parent) && at.parent.right === at)) return [];
      for (let at = without; at && !isFunction(at); at = at.parent) {
        if ((ts.isConditionalExpression(at) || ts.isIfStatement(at)) && ASKS.test(testOf(at).getText())) return [];
        if (ts.isStatement(at) && ts.isBlock(at.parent) && at.parent.statements.some((before) =>
          before.pos < at.pos && ts.isIfStatement(before) && ASKS.test(before.expression.getText()))) return [];
      }
      return [waiting];
    });
  };

  /** The options of the useMutation, or the call of mutate, that ``callback`` belongs to. */
  const answering = (callback) => {
    const property = callback.parent;
    if (!ts.isPropertyAssignment(property) || !CALLBACK.test(property.name.getText())) return null;
    const call = property.parent.parent;
    if (calls(call, "useMutation")) return "options";
    return ts.isCallExpression(call) ? "call" : null;
  };
  /** Whether ``name`` stands for a value of the component or hook around ``callback``. */
  const fromAround = (name, callback) => {
    if (ts.isPropertyAccessExpression(name.parent) && name.parent.name === name) return false;
    if (ts.isPropertyAssignment(name.parent) && name.parent.name === name) return false;
    const from = symbolOf(name)?.declarations?.[0];
    return !!from && from.getSourceFile() === file && !within(from, callback) && !!above(from, isFunction);
  };
  /** Whether the text box or other field shows the state that ``setter`` sets. */
  const fieldOf = (setter) => {
    const from = symbolOf(setter)?.declarations?.[0];
    const pair = from && ts.isBindingElement(from) && ts.isArrayBindingPattern(from.parent) ? from.parent : null;
    const state = pair?.elements[0];
    if (!state || !ts.isBindingElement(state) || state === from || !ts.isIdentifier(state.name)) return false;
    return usesOf(state.name).some((use) => {
      const attribute = above(use, (at) => ts.isJsxAttribute(at) || ts.isStatement(at));
      return !!attribute && ts.isJsxAttribute(attribute) && attribute.name.getText() === "value";
    });
  };

  const callbacks = (node) => {
    const answers = answering(node);
    if (!answers) return;
    each(node.body, (at) => {
      if (!ts.isCallExpression(at)) return;
      const callee = at.expression;
      const name = callee.getText();
      const [first] = at.arguments;
      if (/^set[A-Z]/.test(name) && first && !isFunction(first) && ts.isIdentifier(callee)
        && (ts.isStringLiteral(first) && !first.text) && fieldOf(callee)) {
        const guard = above(at, (up) => ts.isIfStatement(up) || up === node);
        if (guard === node || !/===/.test(guard.expression.getText())) report("late-clear", at);
      }
      if (answers !== "options") return;
      if (/setQueryData$/.test(name) && first) {
        const given = first.kind === ts.SyntaxKind.Identifier ? [first] : [];
        each(first, (part) => { if (ts.isIdentifier(part)) given.push(part); });
        if (given.some((part) => fromAround(part, node))) report("late-key", at);
      }
      // A hook's own callback (useCreate(onCreated)): the page it was given by may be gone.
      if (ts.isIdentifier(callee) && at.arguments.length) {
        const from = symbolOf(callee)?.declarations?.[0];
        const hook = from && ts.isParameter(from) ? from.parent : null;
        if (hook && ts.isFunctionDeclaration(hook) && /^use[A-Z]/.test(hook.name?.text ?? "")
          && !node.getText().includes("stillAt(")) report("late-answer", at);
      }
    });
  };

  const navigates = (node) => {
    if (!ts.isIdentifier(node.expression)
      || checker.typeToString(checker.getTypeAtLocation(node.expression)) !== "NavigateFunction") return;
    const around = above(node, isFunction);
    if (!around || around.getText().includes("stillAt(")) return;
    const awaited = around.modifiers?.some((at) => at.kind === ts.SyntaxKind.AsyncKeyword)
      && some(around.body, (at) => ts.isAwaitExpression(at) && at.end <= node.pos);
    const then = ts.isCallExpression(around.parent) && ts.isPropertyAccessExpression(around.parent.expression)
      && ["then", "catch", "finally"].includes(around.parent.expression.name.text);
    if (awaited || then || answering(around) === "options") report("late-answer", node);
  };

  // A table whose rows the server orders has no order of its own to break.
  const sorts = /getSortedRowModel|<(DataTable|SortableTable)\b/.test(file.text);
  const sorting = (node) => {
    const name = ts.isPropertyAccessExpression(node.expression) ? node.expression.name.text : node.expression.getText();
    const [first, second] = node.arguments;
    if (name === "useReactTable" && first && /getSortedRowModel/.test(first.getText())
      && !/defaultColumn/.test(first.getText())) report("missing-sorted", node);
    if (name === "accessor" && first && !/enableSorting: false/.test(second?.getText() ?? "")) {
      const row = checker.getTypeAtLocation(node.expression.expression).aliasTypeArguments?.[0];
      const cell = ts.isStringLiteral(first) ? row?.getProperty(first.text) : null;
      const value = ts.isArrowFunction(first)
        ? checker.getReturnTypeOfSignature(checker.getSignatureFromDeclaration(first))
        : cell && checker.getTypeOfSymbolAtLocation(cell, first);
      if (value && ((value.isUnion() ? value.types : [value]).some((part) => part.flags & ts.TypeFlags.Null)
        || some(first, (at) => (ts.isIdentifier(at) && at.text === "NaN")
          || (sorts && ts.isStringLiteral(at) && !at.text && ts.isBinaryExpression(at.parent)
            && !above(at, ts.isTemplateSpan)))))
        report("missing-sorted", node);
    }
    if ((name === "sort" || name === "toSorted") && first) each(first, (at) => {
      if (calls(at, "Number") && at.arguments[0] && missing(at.arguments[0])) report("missing-sorted", at);
    });
  };

  /** The keys of the element a child of a block is, whichever branch it takes. */
  const keysOf = (child) => {
    if (ts.isJsxExpression(child) || ts.isParenthesizedExpression(child)) return child.expression ? keysOf(child.expression) : [];
    if (ts.isConditionalExpression(child)) return [...keysOf(child.whenTrue), ...keysOf(child.whenFalse)];
    if (ts.isBinaryExpression(child)) return keysOf(child.right);
    const tag = ts.isJsxElement(child) ? child.openingElement : ts.isJsxSelfClosingElement(child) ? child : null;
    const key = tag?.attributes.properties.find((at) => ts.isJsxAttribute(at) && at.name.getText() === "key");
    return key ? [[key.initializer.getText(), tag]] : [];
  };
  const siblings = (children) => {
    const taken = new Set();
    for (const child of children) {
      const own = keysOf(child);
      for (const [key, tag] of own) if (taken.has(key)) report("same-key", tag);
      for (const [key] of own) taken.add(key);
    }
  };

  const days = (node) => {
    const instant = (at) => some(at, (part) => ts.isPropertyAccessExpression(part) && /_at$/.test(part.name.text))
      && !some(at, (part) => ts.isCallExpression(part));
    if (calls(node, "formatDay") && node.arguments[0] && instant(node.arguments[0])) report("utc-day", node);
    if (!ts.isPropertyAccessExpression(node.expression) || node.expression.name.text !== "slice"
      || node.arguments.map((at) => at.getText()).join() !== "0,10") return;
    const text = node.expression.expression;
    const now = /toISOString\(\)$/.test(text.getText())
      && some(text, (at) => calls(at, "Date.now") || (ts.isNewExpression(at) && !at.arguments?.length));
    if (now || instant(text)) report("utc-day", node);
  };

  // Identify the router's setter even if it was renamed or passed on to another component.
  const searchChange = (node) => {
    const first = node.arguments[0];
    if (!first || checker.getTypeAtLocation(node.expression).aliasSymbol?.name !== "SetURLSearchParams") return;
    if (checker.getTypeAtLocation(first).getCallSignatures().some((signature) => signature.parameters.length))
      report("stale-search", node);
  };

  const field = (node) => {
    const given = Object.fromEntries(node.attributes.properties.filter(ts.isJsxAttribute)
      .map((at) => [at.name.getText(), at.initializer]));
    const change = given.onChange;
    if (node.tagName.getText() !== "input" || !change || /checkbox|radio|range/.test(given.type?.getText() ?? "")) return;
    const converts = some(change, (at) => ["Number", "parseInt", "parseFloat"].some((name) => calls(at, name)));
    const keeps = some(change, (at) => ts.isCallExpression(at) && /^set[A-Z]/.test(at.expression.getText())
      && at.arguments.length === 1 && /^\w+\.target\.value$/.test(at.arguments[0].getText()));
    if (converts && !keeps) report("typed-number", node);
  };

  // Said without data only, or inside the branch that has none.
  const guarded = (at) => /\bdata\b|isPlaceholderData/.test(at.getText())
    || some(at, (part) => ts.isPrefixUnaryExpression(part) && ts.isIdentifier(part.operand));

  each(file, (node) => {
    if (ts.isPropertyAssignment(node) && node.name.getText() === "placeholderData"
      && !calls(node.initializer, "keepAcross")) report("kept-read", node);

    if (ts.isPropertyAccessExpression(node) && ["error", "isError"].includes(node.name.text)
      && kindOf(node.expression) === "read") {
      const branch = above(node, (at) => ts.isConditionalExpression(at) || ts.isIfStatement(at) || ts.isStatement(at));
      const test = branch && (ts.isConditionalExpression(branch) ? branch.condition
        : ts.isIfStatement(branch) ? branch.expression : null);
      if (test && within(node, test)) {
        const read = node.expression.getText();
        const outer = above(branch, (at) => (ts.isConditionalExpression(at) && guarded(at.condition))
          || (ts.isIfStatement(at) && guarded(at.expression)) || isFunction(at));
        const shown = ts.isIfStatement(branch) ? branch.thenStatement : branch.whenTrue;
        const instead = ts.isIfStatement(branch) || some(branch.whenFalse, (at) =>
          ts.isJsxElement(at) || ts.isJsxSelfClosingElement(at) || ts.isJsxFragment(at));
        if (!guarded(test) && (!outer || isFunction(outer)) && instead
          && some(shown, (at) => ts.isPropertyAccessExpression(at) && at.getText() === `${read}.error`))
          report("failure-hides-content", node);
      }
      const shows = above(node, (at) => (ts.isBinaryExpression(at) && within(node, at.left)
        && at.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken && ts.isParenthesizedExpression(at.right))
        || ts.isStatement(at));
      if (ts.isPrefixUnaryExpression(node.parent) && shows && ts.isBinaryExpression(shows)
        && !/\bdata\b/.test(shows.left.getText()) && some(shows.right, (at) => ts.isJsxSelfClosingElement(at)
          || ts.isJsxOpeningElement(at)) && !some(shows.right, isPlaceholder) && !above(shows, (at) => (ts.isConditionalExpression(at) && guarded(at.condition))))
        report("failure-hides-content", node);
    }

    // One of several reads in a callback (`reads.some((read) => ...)`) is judged with the others.
    const listed = ts.isParameter(node) && ts.isCallExpression(node.parent.parent);
    const given = ts.isVariableDeclaration(node) || ts.isBindingElement(node) || (ts.isParameter(node) && !listed);
    if (given && ts.isIdentifier(node.name)) {
      const kind = kindOf(node.name);
      const parts = kind && taken(node.name);
      if (kind === "read") {
        for (const [name, at] of parts ?? []) if (name === "data")
          for (const waiting of waits(at)) report("unsaid-read", waiting);
        if (parts?.length && !parts.some(([name]) => FAILURE.has(name)) && parts.some(([name]) => WAIT.has(name)))
          report("unsaid-read", node);
      }
      if (parts?.length && !parts.some(([name]) => FAILURE.has(name))) {
        const said = kind === "write" && parts.every(([name, at]) => !/^mutate/.test(name)
          || name === "mutateAsync" || (ts.isCallExpression(at.parent) && /\bonError\b/.test(at.parent.getText())));
        if (kind === "write" && !said) report("unsaid-write", node);
      }
    }

    if (ts.isAsExpression(node) && node.type.getText() !== "const") {
      let value = node.expression;
      while (ts.isParenthesizedExpression(value) || ts.isBinaryExpression(value))
        value = ts.isBinaryExpression(value) ? value.left : value.expression;
      if (ts.isCallExpression(value) && ts.isPropertyAccessExpression(value.expression)
        && value.expression.name.text === "get" && checker.typeToString(checker.getTypeAtLocation(value.expression.expression)) === "URLSearchParams")
        report("link-value", node);
    }

    if (ts.isArrowFunction(node) || ts.isFunctionExpression(node)) callbacks(node);
    if (ts.isCallExpression(node)) { navigates(node); sorting(node); days(node); searchChange(node); }
    if (ts.isJsxSelfClosingElement(node) || ts.isJsxOpeningElement(node)) field(node);
    if (ts.isJsxElement(node) || ts.isJsxFragment(node)) siblings(node.children);
  });
  return [...found.values()];
}

if (import.meta.url === pathToFileURL(process.argv[1] ?? "").href) {
  const found = problems();
  for (const { file, line, rule, text } of found) console.error(`${file}:${line} ${rule}: ${text.slice(0, 160)}`);
  for (const rule of new Set(found.map((item) => item.rule))) console.error(`\n${rule}: ${RULES[rule]}`);
  process.exitCode = found.length ? 1 : 0;
}
