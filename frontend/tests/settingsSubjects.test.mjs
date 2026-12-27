import assert from "node:assert/strict";
import test from "node:test";
import { load } from "./load.mjs";

const { subjectGroups, wantedSubject } = await load("lib/settingsSubjects.ts");
const at = (id, group = "data", label = id) => ({ id, label, group });
const blocks = [
  { id: "colors", order: 0, subject: at("display", "mine") },
  { id: "data-requests", order: 100, subject: at("requests", "manage") },
  { id: "key", order: 50, subject: at("series") },
  { id: "state", order: 18, subject: at("series") },
  { id: "data-tasks", order: 2, subject: at("tasks") },
  { id: "data-health", order: 0, subject: at("status") },
];
const subjects = subjectGroups(blocks).flatMap((group) => group.subjects);
const wanted = (search, hash = "") => wantedSubject(subjects, { search, hash }, "tasks", "status");

test("blocks of one subject stand together, groups and subjects in order", () => {
  assert.deepEqual(subjectGroups(blocks).map(({ group, subjects }) => [group,
    subjects.map((subject) => [subject.id, subject.blocks.map((block) => block.id)])]), [
    ["mine", [["display", ["colors"]]]],
    ["data", [["status", ["data-health"]], ["tasks", ["data-tasks"]], ["series", ["state", "key"]]]],
    ["manage", [["requests", ["data-requests"]]]],
  ]);
});

test("a group without subjects is left out", () => {
  assert.deepEqual(subjectGroups(blocks.slice(0, 1)).map(({ group }) => group), ["mine"]);
});

test("an address names a subject, a block's anchor or the tasks' filters", () => {
  assert.equal(wanted(""), "status");
  assert.equal(wanted("?tab=series"), "series");
  assert.equal(wanted("?tab=gone"), "status");
  assert.equal(wanted("", "#key"), "series");
  assert.equal(wanted("", "#data-health/disk_low"), "status");
  assert.equal(wanted("?tab=tasks", "#data-requests"), "requests");
  assert.equal(wanted("?category=history"), "tasks");
  assert.equal(wanted("", "#nothing"), "status");
});
