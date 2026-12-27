import { useEffect, useRef } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useGuest } from "@/lib/access";
import { client, unwrap } from "@/lib/api-client";

/**
 * A stock's sector and industry group, the server's (S&P 500 GICS, else Yahoo's sector, else
 * none). When it waits for an identity refresh that was never asked for, the owner's page asks
 * once and reads again until it is done. A guest's page does not ask (each code asked counts
 * towards their daily limit): it shows what is known. ``checking``: no sector yet, being asked.
 */
export function useClassification(ticker: string | null | undefined) {
  const queryClient = useQueryClient();
  const key = ["classification", ticker];
  // read-ok: the words that could not be read are left out.
  const query = useQuery({
    queryKey: key,
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/securities/{symbol}/classification", { params: { path: { symbol: ticker! } }, signal })),
    enabled: !!ticker,
    staleTime: 60_000,
    refetchInterval: (state) => (state.state.data?.refresh === "pending" ? 3_000 : false),
  });
  // read-ok: asked by the page itself; the page then says what is known.
  const refresh = useMutation({
    mutationFn: () => unwrap(client.POST("/api/v1/securities/{symbol}/classification/refresh", { params: { path: { symbol: ticker! } } })),
    // The key as it was when asked: the page may be about another by the time this answers.
    onMutate: () => key,
    onSuccess: (data, _asked, key) => queryClient.setQueryData(key, data),
  });
  const asked = useRef<string | null>(null);
  const data = query.data;
  const asks = !useGuest();
  useEffect(() => {
    if (asks && ticker && data?.refresh === "needed" && asked.current !== ticker) {
      asked.current = ticker;
      refresh.mutate();
    }
  }, [data?.refresh, ticker, asks]); // eslint-disable-line react-hooks/exhaustive-deps
  const checking = !!data && !data.sector
    && (data.refresh === "pending" || (asks && data.refresh === "needed"));
  return { data, checking };
}
