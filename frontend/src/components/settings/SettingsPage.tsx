import { useEffect, useRef, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Navigate, useLocation, useNavigationType } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { client, unwrap } from "@/lib/api-client";
import { orderedSections, usePageTools } from "@/lib/pageExtensions";
import { settingAnchor } from "@/lib/settings";
import { subjectGroups, wantedSubject, type Subject, type SubjectBlock } from "@/lib/settingsSubjects";
import { Automatic } from "@/components/data/Automatic";
import { GuestAccess } from "@/components/data/GuestAccess";
import { Health } from "@/components/data/Health";
import { IndexLists } from "@/components/data/IndexLists";
import { LongPricesRefresh } from "@/components/data/LongPricesRefresh";
import { RequestCounts } from "@/components/data/RequestCounts";
import { TaskList } from "@/components/data/TaskList";
import { TiingoSource } from "@/components/data/TiingoSource";
import { LongPrices } from "@/components/data/LongPrices";
import { SystemStatus } from "@/components/shell/SystemStatus";
import { PageHead } from "@/components/layout/page-head";
import { SettingsLayout } from "@/components/layout/settings-layout";
import { SettingsBlock, useSettingsSections } from "./sections";

type Block = SubjectBlock & { content: ReactNode };

/** The subjects with a page of their own, by the address it has always had. */
const PAGES: Record<string, string> = { supplement: "/data/supplement", diagnostics: "/data/diagnostics" };

const STATUS: Subject = { id: "status", label: "ui.data.system", group: "data" };
const TASKS: Subject = { id: "tasks", label: "ui.data.tasks", group: "data" };
const AUTOMATIC: Subject = { id: "automatic", label: "ui.data.automatic", group: "data" };
const PRICES: Subject = { id: "prices", label: "ui.data.prices", group: "data" };
const SUPPLEMENT: Subject = { id: "supplement", label: "ui.supplement.title", group: "data" };
const DIAGNOSTICS: Subject = { id: "diagnostics", label: "ui.data.diagnostics", group: "manage" };
const GUESTS: Subject = { id: "guests", label: "ui.guest.owner.title", group: "manage" };
const REQUESTS: Subject = { id: "requests", label: "ui.data.requests.title", group: "manage" };

/** The blocks about the data that every checkout has; the modules' (order 10 and on) come after the first ones. */
const CORE: Block[] = [
  { id: "data-health", order: 0, subject: STATUS, content: <Health /> },
  { id: "data-system", order: 1, subject: STATUS, content: <SystemStatus /> },
  { id: "data-tasks", order: 2, subject: TASKS, content: <TaskList /> },
  { id: "data-automatic", order: 3, subject: AUTOMATIC, content: <Automatic /> },
  { id: "data-index-lists", order: 4, subject: AUTOMATIC, content: <IndexLists /> },
  { id: "data-prices", order: 5, subject: PRICES, content: <LongPricesRefresh /> },
  { id: "data-prices-kept", order: 6, subject: PRICES, content: <LongPrices /> },
  { id: "data-tiingo", order: 7, subject: PRICES, content: <TiingoSource /> },
  { id: "data-supplement", order: 8, subject: SUPPLEMENT, content: null },
  { id: "data-guests", order: 100, subject: GUESTS, content: <GuestAccess /> },
  { id: "data-requests", order: 110, subject: REQUESTS, content: <RequestCounts /> },
];

const PROBES: Block = { id: "data-diagnostics", order: 120, subject: DIAGNOSTICS, content: null };
// The development probes are listed only by the development server (npm run dev), never by the
// built interface; their page itself stays reachable.
const DEVELOPMENT = (import.meta as { env?: { DEV?: boolean } }).env?.DEV === true;

const stay = () => {};

/** Every subject of the page: its own, the reader's settings and the installed modules' blocks. */
function useSubjects(probes: boolean) {
  const settings = useSettingsSections().map(({ id, label, order, subject, render }): Block => ({
    id: settingAnchor(id), order, subject: subject ?? { id, label, group: "mine" }, content: render(stay),
  }));
  const data = orderedSections(usePageTools().flatMap((tool) => tool.data ?? []))
    .map(({ id, label, order, subject, content }): Block => ({
      id, order, subject: subject ?? { id, label, group: "data" }, content,
    }));
  return subjectGroups([...CORE, ...(probes ? [PROBES] : []), ...settings, ...data]);
}

/** How many problems the health check has, for the list of subjects; a note is none. */
function useProblemCount() {
  const { data } = useQuery({
    queryKey: ["system-health"],
    queryFn: () => unwrap(client.GET("/api/v1/system/health")),
    staleTime: 30_000,
  });
  return data?.groups?.filter((group) => group.severity !== "info").length ?? 0;
}

/** How long an anchor's place is kept while the blocks above it fill in, and it is marked. */
const ANCHOR_MS = 4000;

/**
 * Brings the block an address names into view and marks it. The blocks above it may still be
 * read: it is brought back as they grow, until the reader scrolls or a few seconds have passed.
 * Another subject starts at its top.
 */
function useAnchor(subject: string) {
  const { hash, key } = useLocation();
  const returning = useNavigationType() === "POP";
  const box = useRef<HTMLDivElement>(null);
  const last = useRef(subject);
  useEffect(() => {
    const changed = last.current !== subject;
    last.current = subject;
    const id = decodeURIComponent(hash.slice(1));
    if (!id) {
      if (changed && !returning) window.scrollTo({ top: 0, behavior: "instant" });
      return;
    }
    let lit: HTMLElement | null = null;
    const place = () => {
      const target = document.getElementById(id);
      if (!target || !box.current?.contains(target)) return;
      // The first block is under the page's head: no reason to leave that out of view.
      if (target === box.current.firstElementChild) window.scrollTo({ top: 0, behavior: "instant" });
      else target.scrollIntoView({ block: "start", behavior: "instant" });
      if (lit === target) return;
      lit = target;
      target.focus({ preventScroll: true });
      if (target !== box.current.firstElementChild) target.setAttribute("data-highlight", "");
    };
    const observer = new ResizeObserver(place);
    if (box.current) observer.observe(box.current);
    const events = ["wheel", "touchstart", "keydown", "pointerdown"] as const;
    const stop = () => {
      observer.disconnect();
      window.clearTimeout(timer);
      lit?.removeAttribute("data-highlight");
      for (const event of events) window.removeEventListener(event, stop);
    };
    const timer = window.setTimeout(stop, ANCHOR_MS);
    for (const event of events) window.addEventListener(event, stop, { passive: true });
    place();
    return stop;
  }, [subject, hash, key]); // eslint-disable-line react-hooks/exhaustive-deps
  return box;
}

const addressOf = (id: string) => PAGES[id] ?? (id === STATUS.id ? "/data" : `/data?tab=${id}`);

type Groups = ReturnType<typeof useSubjects>;

/** The page around one subject: its head and the list of all of them. */
function Subjects({ groups, current, wide, children }: {
  groups: Groups; current: string; wide?: boolean; children: ReactNode;
}) {
  const { t } = useTranslation();
  const problems = useProblemCount();
  return (
    <SettingsLayout head={<PageHead title={t("ui.page.data")} />} label={t("ui.settings.tabs_label")} current={current} wide={wide}
      groups={groups.map((group) => ({
        label: t(`ui.data.group.${group.group}`),
        items: group.subjects.map(({ id, label }) => ({
          key: id, label: t(label), to: addressOf(id),
          mark: id === STATUS.id && problems > 0
            ? <span data-problems className="text-warn">{t("ui.health.issues", { count: problems })}</span> : undefined,
        })),
      }))}>
      {children}
    </SettingsLayout>
  );
}

/** A subject with a page of its own, in the same place among the others. */
export function SubjectPage({ subject, wide, children }: { subject: "supplement" | "diagnostics"; wide?: boolean; children: ReactNode }) {
  const groups = useSubjects(DEVELOPMENT || subject === DIAGNOSTICS.id);
  return <Subjects groups={groups} current={subject} wide={wide}>{children}</Subjects>;
}

/** Settings and data in one page: the subjects at the left, the blocks of the one in the address at the right. */
export function SettingsPage() {
  const location = useLocation();
  const groups = useSubjects(DEVELOPMENT);
  const subjects = groups.flatMap((group) => group.subjects);
  const current = wantedSubject(subjects, location, TASKS.id, STATUS.id);
  const shown = subjects.find((subject) => subject.id === current)!;
  const box = useAnchor(current);
  if (PAGES[current]) return <Navigate to={PAGES[current]} replace />;
  return (
    <Subjects groups={groups} current={current}>
      <div key={current} ref={box} data-subject-shown={current} className="flex min-w-0 flex-col gap-blocks">
        {shown.blocks.map((block) => <SettingsBlock key={block.id} id={block.id}>{block.content}</SettingsBlock>)}
      </div>
    </Subjects>
  );
}
