import { test } from "./fixtures";
import { checkRequestCounts } from "./request-counts";

const title = "outbound request counts open into a per-day table with errors marked";

test(title, async ({ page, text }, info) => {
  await checkRequestCounts(page, info, text, ["sec", "yahoo", "index_lists"], {
    "sec|0": { status_4xx: 2 },
    "yahoo|1": { timeouts: 3, status_5xx: 1 },
    "index_lists|3": { failures: 1 },
  }, "request-counts");
});
