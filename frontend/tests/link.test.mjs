import assert from "node:assert/strict";
import { test } from "node:test";
import { load } from "./load.mjs";

const { changedSearch } = await load("lib/link.ts");
const { cleanFeedSearch } = await load("lib/insiderFeed.ts");
const { withChoice } = await load("lib/urlChoice.ts");

test("consecutive choices share the latest address before the page renders", () => {
  const address = new URL("https://example.org/data?tab=tasks");
  const choose = (key, value) => {
    address.search = changedSearch("/data", address, params => withChoice(params, key, value, "")).toString();
  };
  choose("category", "history");
  choose("kind", "sec");
  assert.equal(address.search, "?tab=tasks&category=history&kind=sec");
  choose("category", "all");
  assert.equal(address.search, "?tab=tasks&category=all&kind=sec");

  // Back or Forward can replace the search without a click in the page.
  address.search = "?tab=tasks&by=me";
  choose("kind", "prices");
  assert.equal(address.search, "?tab=tasks&by=me&kind=prices");
});

test("a change from the previous page cannot edit the new address", () => {
  const address = new URL("https://example.org/data?tab=tasks");
  assert.equal(changedSearch("/", address, () => assert.fail("left the page")), null);
  assert.equal(changedSearch("/data", address, () => null), null);
});

test("late feed cleanup leaves newer choices alone and drops only defaults or invalid values", () => {
  const search = new URLSearchParams("order=transaction&filter=all");
  assert.equal(cleanFeedSearch(search), null);
  assert.equal(cleanFeedSearch(new URLSearchParams("filter=focus&index=sp500&order=transaction")).toString(),
    "index=sp500&order=transaction");
  assert.equal(cleanFeedSearch(new URLSearchParams("filter=buy&order=accepted")).toString(), "filter=buy");
  assert.equal(cleanFeedSearch(new URLSearchParams("filter=unknown&order=unknown&n=5")).toString(), "n=5");
});
