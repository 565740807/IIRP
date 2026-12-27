import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { useLocation } from "react-router-dom";
import { FEATURES } from "@/features";
import { originPage } from "@/lib/navigation";

/** A page to go back to, by its name. */
export type Crumb = { label: ReactNode; to?: string; state?: unknown };

/** Page name for the top bar, the document title and breadcrumbs. */
export function pageKey(pathname: string) {
  if (pathname === "/") return "home";
  if (pathname.startsWith("/insiders")) return "insiders";
  if (pathname.startsWith("/sectors")) return "sectors";
  if (pathname.startsWith("/analysis")) return "analysis";
  if (pathname.startsWith("/data")) return "data";
  if (pathname.startsWith("/companies/")) return "company";
  if (pathname.startsWith("/people/")) return "person";
  if (pathname.startsWith("/transactions/")) return "transaction";
  if (pathname.startsWith("/market/")) return "market";
  const owns = (path: string) => pathname === path || pathname.startsWith(`${path}/`);
  const feature = FEATURES.find((item) => owns(item.path));
  return feature ? feature.key : "not_found";
}

/** A detail page's first breadcrumb: the section page it was opened from, else Insider. */
export function useOriginCrumb(): Crumb {
  const { t } = useTranslation();
  const origin = originPage(useLocation().state);
  const key = origin ? pageKey(origin.pathname) : "not_found";
  if (!origin || key === "not_found") return { label: t("ui.page.insiders"), to: "/insiders" };
  return { label: t(`ui.page.${key}`), to: origin.to, state: origin.state };
}
