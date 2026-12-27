import type { ComponentProps, ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { useSections } from "@/lib/currentSection";
import { PageHead, type PageTime } from "@/components/layout/page-head";

/**
 * The head of a section's pages: the section's name, a tab for each of its pages (none for a
 * section with one page) and, from a page that draws the head itself (``SectionTab.head``), what
 * PageHead has room for: the way back from a page below one of them, marks, the time of its data,
 * its actions and a gray line.
 */
export function SectionHead({ back, after, time, actions, note, className }: {
  back?: ComponentProps<typeof PageHead>["back"];
  after?: ReactNode;
  time?: PageTime;
  actions?: ReactNode;
  note?: ReactNode;
  className?: string;
}) {
  const { t } = useTranslation();
  const { current, href } = useSections();
  if (!current) return null;
  const { section, tab } = current;
  const name = t(section.label);
  return (
    <div data-section-head={section.key} className={className}>
      <PageHead title={name} back={back} tabsLabel={t("ui.nav.section", { section: name })} current={tab.key}
        tabs={section.tabs.map((item) => ({ key: item.key, label: t(item.label), to: href(item) }))}
        after={after} time={time} actions={actions} note={note} />
    </div>
  );
}
