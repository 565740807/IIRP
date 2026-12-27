import type { Read } from "@/components/ui/read-state";

const still = { isFetching: false, failureCount: 0, failureReason: null, refetch: () => undefined };

/** The results of useQuery an example needs, without a server. */
export const answered = <T>(data: T): Read<T> => ({ ...still, data, error: null });
export const waiting = <T>(): Read<T> => ({ ...still, data: undefined, error: null, isFetching: true });
export const failed = <T>(message: string, data?: T): Read<T> =>
  ({ ...still, data, error: new Error(message), failureCount: 1, failureReason: null });
