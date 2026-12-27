import type { ApiError } from "@/lib/api-client";
import { decodeMessage } from "@/i18n";
import { guestRefused } from "@/lib/access";

/**
 * A moment of database contention (the server's http.database_busy answer) is retried
 * quietly: background reads and requests ask again after BUSY_RETRY_MS, and only the
 * failure after BUSY_RETRIES busy answers in a row is shown, as a short note.
 */
export const BUSY_RETRY_MS = 5_000;
export const BUSY_RETRIES = 3;

export function databaseBusy(error: unknown) {
  const failure = error as Partial<ApiError> | null;
  return failure?.status === 503 && decodeMessage(failure.detail)?.code === "http.database_busy";
}

/**
 * Query retries: busy answers up to BUSY_RETRIES times, a guest's refusal never (it would be
 * refused again), any other failure once.
 */
export function retryQuery(failures: number, error: unknown) {
  if (guestRefused(error)) return false;
  return failures < (databaseBusy(error) ? BUSY_RETRIES : 1);
}

export function retryQueryDelay(failures: number, error: unknown) {
  return databaseBusy(error) ? BUSY_RETRY_MS : Math.min(1000 * 2 ** failures, 30_000);
}

/** Whether a failed background request asks again shortly instead of reporting; counts the run. */
export function retryQuietly(error: unknown, busyInRow: { current: number }) {
  if (!databaseBusy(error)) return false;
  busyInRow.current += 1;
  return busyInRow.current <= BUSY_RETRIES;
}
