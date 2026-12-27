import type { ReactNode } from "react";
import { PageContribution, type DigestSection } from "@/lib/pageExtensions";

// Set to "1" in the page's session storage by a test before the application loads.
const KEY = "iirp.e2e.digest";

function installed() {
  try {
    return sessionStorage.getItem(KEY) === "1";
  } catch {
    return false;
  }
}

const PROBE: DigestSection = { id: "e2e-probe", label: "e2e-probe", order: 15,
  content: <section id="e2e-probe" data-e2e-digest-probe>probe</section> };

/**
 * A block beside the day's news for the browser suite, built only into its own run: a module that
 * is "installed" only when a test stored ``iirp.e2e.digest``; otherwise it contributes nothing,
 * as a module left out of a checkout.
 */
export function shellExtension({ children }: { children: ReactNode }) {
  return installed() ? <PageContribution value={{ digest: [PROBE] }}>{children}</PageContribution> : <>{children}</>;
}
