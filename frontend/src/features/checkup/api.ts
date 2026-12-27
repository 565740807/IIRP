import { useQuery } from "@tanstack/react-query";
import { contractClient, unwrap } from "@/lib/api-client";
import type { components, paths } from "./generated/api";

/** Requests typed from this feature's own contract (openapi.json next to it). */
const client = contractClient<paths>();

export type Checkup = components["schemas"]["Checkup"];
export type CheckupItem = components["schemas"]["Item"];
export type CheckupQuarter = components["schemas"]["Quarter"];

/** A company's checkup as the worker last computed it (once a day at most). */
export function useCheckup(issuer: string) {
  return useQuery({
    queryKey: ["checkup", issuer],
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/checkup/{issuer_id}",
      { params: { path: { issuer_id: issuer } }, signal })),
    staleTime: 30 * 60_000,
  });
}
