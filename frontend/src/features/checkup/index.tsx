import { Suspense, useMemo } from "react";
import { useTranslation } from "react-i18next";
import { PageLanguage } from "@/components/PageLanguage";
import { BlockSkeleton } from "@/components/ui/states";
import { EntityContribution, type EntityExtension, type EntityTools } from "@/lib/entityExtensions";
import { part } from "@/lib/parts";

const CheckupView = part(() => import("./CheckupView").then((m) => m.CheckupView),
  { at: ["/companies/:id?tab=checkup"], namespaces: ["checkup"] });

/** Guests read the shared checkups. */
export const guest = ["entityExtension"] as const;

/**
 * On a company's page: the "Checkup" tab, nine financial and trading facts against the S&P 500
 * and five years of quarters. The tab asks for nothing until it is opened.
 */
export const entityExtension: EntityExtension = ({ entity, children }) => {
  const { t } = useTranslation();
  const company = entity.kind === "company" ? entity.id : null;
  const value = useMemo<EntityTools>(() => company ? {
    tabs: [{ key: "checkup", label: t("ui.checkup.tab"), view: (
      <Suspense fallback={<BlockSkeleton height="h-96" />}>
        <PageLanguage namespaces={["checkup", "translation"]}><CheckupView issuer={company} /></PageLanguage>
      </Suspense>) }],
  } : {}, [company, t]);
  return <EntityContribution value={value}>{children}</EntityContribution>;
};
