import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { useGuest } from "@/lib/access";
import { useDisplaySettings } from "@/lib/display";
import { OPEN_SETTINGS, settingAnchor } from "@/lib/settings";
import { PageLanguage } from "@/components/PageLanguage";
import { BlockSkeleton } from "@/components/ui/states";
import { DRAWER_PROMPT, RecoveryBoundary } from "@/components/ui/recovery";

const SettingsSheet = lazy(() => import("./SettingsSheet").then(module => ({ default: module.SettingsSheet })));

/**
 * The settings beside the page, opened from anywhere (``openSettings``); their code loads when
 * they open. On the settings page itself the section is shown in its place there.
 */
export function SettingsWindow() {
  const [open, setOpen] = useState(false);
  const [tab, setTab] = useState("display");
  useDisplaySettings();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const here = !useGuest() && pathname === "/data";
  const show = useRef((_section: string) => {});
  show.current = (section) => {
    if (here) return void navigate(`/data#${settingAnchor(section)}`);
    setTab(section);
    setOpen(true);
  };
  useEffect(() => {
    const listener = (event: Event) => show.current((event as CustomEvent<string>).detail);
    window.addEventListener(OPEN_SETTINGS, listener);
    return () => window.removeEventListener(OPEN_SETTINGS, listener);
  }, []);
  return open && <RecoveryBoundary onDismiss={() => setOpen(false)} className={DRAWER_PROMPT}>
    <Suspense fallback={<BlockSkeleton height="h-screen" className="fixed top-0 right-0 z-50 w-[600px] max-w-[calc(100%-3rem)]" />}>
      <PageLanguage namespaces={["settings", "translation"]}><SettingsSheet open={open} setOpen={setOpen} tab={tab} setTab={setTab} /></PageLanguage>
    </Suspense>
  </RecoveryBoundary>;
}
