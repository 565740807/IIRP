import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { problems, program, RULES } from "../check-reads.mjs";

const SAMPLE = fileURLToPath(new URL("samples/reads.tsx", import.meta.url));
// One program for both: reading the types takes most of the time.
const found = problems(program([SAMPLE]), [SAMPLE]);
const isSample = (item) => item.file === path.join("tests", "samples", "reads.tsx");

test("no page shows another's data, waits forever on a failure or loses what is typed", () => {
  const broken = found.filter((item) => !isSample(item))
    .map(({ file, line, rule, text }) => `${file}:${line} ${rule}: ${RULES[rule]}\n    ${text}`);
  assert.deepEqual(broken, [], `\n${broken.join("\n")}`);
});

test("each rule finds what it is for and nothing beside it", () => {
  const expected = fs.readFileSync(SAMPLE, "utf8").split("\n").flatMap((text, index) => {
    const rule = /expect: ([\w-]+)/.exec(text)?.[1];
    return rule ? [`${index + 1} ${rule}`] : [];
  });
  assert.deepEqual(found.filter(isSample).map(({ line, rule }) => `${line} ${rule}`).sort(), expected.sort());
  assert.deepEqual(Object.keys(RULES).filter((rule) => !expected.some((item) => item.endsWith(` ${rule}`))), []);
});
