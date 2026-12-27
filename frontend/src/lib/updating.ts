import { useState } from "react";

/**
 * Whether a read shows what was read before this block opened (kept from an earlier visit,
 * or read ahead of it) while it is read again: the block's "updating" mark.
 */
export function useUpdating(read: {
  isFetching: boolean;
  isPlaceholderData: boolean;
  dataUpdatedAt: number;
  data?: unknown;
}) {
  const [opened] = useState(() => Date.now());
  return read.isFetching && read.data !== undefined && !read.isPlaceholderData
    && read.dataUpdatedAt < opened;
}
