/** Where a guest's save of an event list stands: the list first, then its analysis, as two
 * requests. Each keeps its request id across retries of the same save. */
export type GuestSave = {
  key: string;
  setRequestId: string;
  setId: string | null;
  analysisKey: string | null;
  analysisRequestId: string;
};

/** Save a guest's list, then ask for its analysis. Once the list is saved, a retry sends only
 * the analysis, with the same request id while its choices are the same; an answer lost or a
 * refusal (too many open requests) never saves the list twice nor asks for two analyses.
 * ``setKey`` names the list (kind, text, title), ``analysisKey`` the analysis's choices. */
export async function saveThenAnalyze<S extends { set: { id: string } }, A>(
  state: { current: GuestSave | null },
  setKey: string,
  analysisKey: string,
  saveSet: (requestId: string) => Promise<S>,
  onSaved: (saved: S) => void,
  analyze: (setId: string, requestId: string) => Promise<A>,
  newId: () => string = () => crypto.randomUUID(),
): Promise<A> {
  if (state.current?.key !== setKey) {
    state.current = { key: setKey, setRequestId: newId(), setId: null, analysisKey: null, analysisRequestId: "" };
  }
  const step = state.current;
  if (step.setId === null) {
    const saved = await saveSet(step.setRequestId);
    step.setId = saved.set.id;
    // In the saved lists at once, whatever the analysis's answer.
    onSaved(saved);
  }
  if (step.analysisKey !== analysisKey) {
    step.analysisKey = analysisKey;
    step.analysisRequestId = newId();
  }
  const analysis = await analyze(step.setId, step.analysisRequestId);
  if (state.current === step) state.current = null;
  return analysis;
}
