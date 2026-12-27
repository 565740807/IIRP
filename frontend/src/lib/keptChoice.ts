import { useCallback, useState } from "react";
import { useLocation, useNavigationType } from "react-router-dom";

/**
 * The chosen row of a list, kept for the way back to the page (not in its address, which a held
 * arrow key would change many times a second). A page opened anew starts without a choice.
 */
export function useKeptChoice(name: string) {
  const { pathname } = useLocation();
  const key = `iirp.choice.${pathname}.${name}`;
  const returning = useNavigationType() === "POP";
  const [choice, setChoice] = useState<string | null>(() => {
    try {
      return returning ? sessionStorage.getItem(key) : null;
    } catch {
      return null;
    }
  });
  const choose = useCallback((id: string | null) => {
    setChoice(id);
    try {
      if (id === null) sessionStorage.removeItem(key); else sessionStorage.setItem(key, id);
    } catch {
      // Without storage the choice holds for this visit.
    }
  }, [key]);
  return [choice, choose] as const;
}
