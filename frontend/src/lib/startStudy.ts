import { useRef } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { savedConditions, useCreateAnalysis, type SeasonalKind } from "@/lib/analysis";
import { askedFrom, stillAt } from "@/lib/askedFrom";
import { sourceContext } from "@/lib/navigation";

/**
 * Start a stock's monthly or interval study at once, with the conditions last used
 * there, as "Start" would (the server reuses an equal result it already holds), and
 * open its result, unless the reader has gone elsewhere by then. A second start before
 * the answer starts nothing more. A start that fails opens the study page with the code
 * filled in and the error.
 */
export function useStartStudy() {
  const location = useLocation();
  const navigate = useNavigate();
  const from = sourceContext(location);
  // Set at once, unlike the mutation's pending state, so a double click starts one analysis.
  const starting = useRef(false);
  const chosen = useRef<SeasonalKind>("monthly");
  const create = useCreateAnalysis((id) =>
    navigate(`/analysis/${chosen.current}?id=${id}`, { state: from }));
  const start = (run: SeasonalKind, ticker: string) => {
    if (starting.current) return;
    starting.current = true;
    chosen.current = run;
    const values = savedConditions(run);
    const asked = askedFrom();
    create.mutate({
      request_id: crypto.randomUUID(), kind: run, tickers: [ticker],
      historical_years: values.years, benchmark: values.benchmark,
      sector_benchmark: values.sector_benchmark, start_mmdd: values.start, end_mmdd: values.end,
    }, {
      onError: (error) => {
        if (stillAt(asked)) navigate(`/analysis/${run}?tickers=${encodeURIComponent(ticker)}`,
          { state: { ...from, startError: error.message } });
      },
      onSettled: () => { starting.current = false; },
    });
  };
  return { start, pending: create.isPending ? chosen.current : null };
}
