import type { ApiError } from "@/lib/api-client";

/** Answers after which what a read showed is no longer there, or no longer the reader's to see. */
const GONE = [403, 404, 410];

/**
 * The failure to show in place of a read's content: its first read failed, or a later one says
 * that what was shown is gone. Any other refresh that fails (the server restarting, a busy
 * moment) leaves the content, and what the reader is editing in it, where they are.
 */
export function readFailure(read: { data?: unknown; error: Error | null }): Error | null {
  if (!read.error) return null;
  return read.data === undefined || GONE.includes((read.error as ApiError).status) ? read.error : null;
}
