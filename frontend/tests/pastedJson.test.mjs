import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const { pastedPlaces, placeIssues } = await load("lib/pastedJson.ts");

const ITEMS = `{"events": [
  {"ticker": "SAMP", "date": "2026-10-28",
   "note": "a \\"quoted\\" [bracket] {brace}, and: more",
   "context": [
     {"date": "2026-10-20", "title": "one"},
     {"date": "2026-10-21",
      "url": "x"}
   ],
   "earnings": {"eps_actual": 1.2,
     "guidance": "up"}},
  {"ticker": "SAMP",
   "date": "bad"}
]}`;
const line = (text, issue, list) => placeIssues(text, [{ message: "m", ...issue }], list)[0].line;
const invalid = (line, column, reason) =>
  JSON.stringify({ code: "events.input.invalid_json", params: { line, column, reason } });

test("an item and its fields are found by the names the server gives them", () => {
  assert.equal(line(ITEMS, { index: 1 }), 2);
  assert.equal(line(ITEMS, { index: 1, field: "date" }), 2);
  assert.equal(line(ITEMS, { index: 1, field: "context[2].url" }), 7);
  assert.equal(line(ITEMS, { index: 1, field: "earnings.guidance" }), 10);
  assert.equal(line(ITEMS, { index: 2 }), 11);
  assert.equal(line(ITEMS, { index: 2, field: "date" }), 12);
});

test("a missing field points at its item, a field of the document at itself", () => {
  assert.equal(line(ITEMS, { index: 2, field: "fiscal_year" }), 11);
  assert.equal(line(ITEMS, { field: "events" }), 1);
  assert.equal(line(ITEMS, { field: "schema_version" }), null);
  assert.equal(line(ITEMS, {}), null);
  assert.equal(line(ITEMS, { index: 9 }), null);
});

test("the fence and blank lines around the JSON count as lines of the box", () => {
  const pasted = `\n\n\`\`\`json\n${ITEMS}\n\`\`\`\n`;
  assert.equal(line(pasted, { index: 2, field: "date" }), 15);
  // The server counts from the start of the JSON: its line 2 is line 5 here.
  const [issue] = placeIssues(pasted, [{ message: invalid(2, 7, "Expecting ',' delimiter") }]);
  assert.equal(issue.line, 5);
  assert.deepEqual(issue.message, { code: "ui.ai.json.invalid",
    params: { column: 7, reason: { code: "ui.ai.json.comma", params: {} } } });
});

test("a bare list and another key hold items too", () => {
  assert.equal(line(`[\n{"a": 1},\n{"a": 2}]`, { index: 2, field: "a" }), 3);
  assert.equal(line(`{"dividends": [\n{"amount": 1}]}`, { index: 1, field: "amount" }, "dividends"), 2);
});

test("text that is no JSON says so, and an unknown reason is kept", () => {
  const [none] = placeIssues("Here are the dates:", [{ message: invalid(1, 1, "Expecting value") }]);
  assert.deepEqual([none.line, none.message.code], [null, "ui.ai.json.none"]);
  const [other] = placeIssues("{", [{ message: invalid(1, 2, "Something new") }]);
  assert.equal(other.message.params.reason, "Something new");
});

test("places are read as far as broken text makes sense", () => {
  const places = pastedPlaces('{"events": [\n{"a": 1},\n{"b": "open');
  assert.equal(places.get("events[1].a"), 2);
  assert.equal(places.get("events[2].b"), 3);
  assert.equal(pastedPlaces("]}{").size, 0);
  assert.equal(pastedPlaces("").size, 0);
});
