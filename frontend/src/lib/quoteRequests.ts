import { client, unwrap } from "@/lib/api-client";
import { BUSY_RETRY_MS, retryQuietly } from "@/lib/busy";

/**
 * One stock quote request for the whole page. Every part of the screen that shows stock
 * quotes (the side panel, the page's tables, a stock's header) subscribes its codes
 * here, and each request carries every subscribed code in POSTs of at most BATCH codes.
 * A change that brings a code not asked for since the last refresh point is sent WAIT_MS
 * after it, together with whatever else changes meanwhile, so the parts of a page that
 * load at different moments share one request; a change with no new code waits for the
 * refresh point. Every request restarts the shared refresh timer, so the next refresh
 * point is a whole period away. So opening a page and each refresh point send one
 * request however many parts show quotes, and the server, which coalesces requests by
 * code, makes one source request. A part hears back (``done``) only from a request that
 * asks for one of its codes anew: every request carries every code, but a code already
 * asked for since the refresh point brings nothing new, so the side panel is not read
 * again for each new batch of codes the page scrolls into view. A request a person asks for
 * (``retry``) is sent as manual, so the server keeps its record; the page's own requests are
 * automatic.
 */
export const WAIT_MS = 1000;
export const BATCH = 200;

type Subscriber = { symbols: readonly string[]; done: () => void; failed: (error: Error) => void };

export function quoteRequests(post: (symbols: string[], manual: boolean) => Promise<unknown>) {
  const subscribers = new Set<Subscriber>();
  const busy = { current: 0 };
  let wait: ReturnType<typeof setTimeout> | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let sending = false;
  let again = false;
  let period = 0;
  // Codes asked for since the last refresh point, and whether that point has come.
  let covered = new Set<string>();
  let due = false;
  // Whether a person asked for the next request.
  let manual = false;

  // A request already on its way carries every code, so one wait at a time.
  const ask = (delay = WAIT_MS) => {
    if (!subscribers.size || wait !== undefined) return;
    wait = setTimeout(() => void send(), delay);
  };

  // Parts told of a failure and not yet of a success since.
  const failed = new Set<Subscriber>();

  // A failure reaches every part with a code in the batch; success the parts with a code the
  // batch asked for anew (``fresh``) and the parts still showing a failure.
  const notify = (chunk: readonly string[], error: Error | null, fresh: ReadonlySet<string>) => {
    for (const subscriber of subscribers) {
      const asked = subscriber.symbols.filter((symbol) => chunk.includes(symbol));
      if (!asked.length) continue;
      if (error) {
        failed.add(subscriber);
        subscriber.failed(error);
      } else if (failed.has(subscriber) || asked.some((symbol) => fresh.has(symbol))) {
        failed.delete(subscriber);
        subscriber.done();
      }
    }
  };

  const send = async () => {
    wait = undefined;
    // Codes asked for while a request is out go in the next one.
    if (sending) { again = true; return; }
    const symbols = [...new Set([...subscribers].flatMap((item) => item.symbols))].sort();
    if (!due && symbols.every((symbol) => covered.has(symbol))) return;
    if (due) covered = new Set();
    const fresh = new Set(symbols.filter((symbol) => !covered.has(symbol)));
    const asked = manual;
    due = manual = false;
    clearTimeout(timer);
    timer = setTimeout(() => { due = true; ask(0); }, period * 1000);
    sending = true;
    for (let start = 0; start < symbols.length; start += BATCH) {
      const chunk = symbols.slice(start, start + BATCH);
      try {
        await post(chunk, asked);
        for (const symbol of chunk) covered.add(symbol);
        busy.current = 0;
        notify(chunk, null, fresh);
      } catch (reason) {
        // A moment of database contention: ask again shortly, and report only a repeated one.
        if (retryQuietly(reason, busy)) {
          manual ||= asked;
          setTimeout(() => ask(0), BUSY_RETRY_MS);
        } else notify(chunk, reason as Error, fresh);
      }
    }
    sending = false;
    if (again) { again = false; ask(); }
  };

  /**
   * Ask for these codes now and at every refresh point until the returned stop is called;
   * ``retry`` asks for every code again at once, even when they were asked for already.
   */
  return (subscriber: Subscriber, seconds: number, retry = false) => {
    subscribers.add(subscriber);
    period = seconds;
    if (retry) due = manual = true;
    ask(retry ? 0 : WAIT_MS);
    return () => {
      subscribers.delete(subscriber);
      failed.delete(subscriber);
      if (subscribers.size) return;
      clearTimeout(wait);
      clearTimeout(timer);
      wait = timer = undefined;
      due = manual = false;
      covered = new Set();
    };
  };
}

export const subscribeQuotes = quoteRequests((symbols, manual) =>
  unwrap(client.POST("/api/v1/insider/quotes", { body: { symbols, manual } })));
