import { useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Clock, Eye, EyeOff, LoaderCircle } from "lucide-react";
import {
  guestCanOpen, useGuest, useSandbox, type GuestAccess, type GuestLimits,
} from "@/lib/access";
import { useGuestRequestsWaiting } from "@/lib/guestRequests";
import { formatEt } from "@/lib/format";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { reachStyle } from "@/components/ui/control";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";

/**
 * The top bar's mark of the guest entry; a click says what a guest can and cannot do. A guest
 * with an identity sees when their saved data is cleared (``expires``), or that nothing is saved,
 * what they may ask for (``limits``) and, turning while any is on its way, how many of their
 * requests for work wait or run; and, while the owner has ``paused`` guests' saving, that.
 */
export function GuestBadge({ expires, limits, paused }: {
  expires: string | null; limits: GuestLimits | null; paused: boolean;
}) {
  const { t } = useTranslation();
  const sandbox = useSandbox();
  const waiting = useGuestRequestsWaiting();
  const time = formatEt(expires, { date: false });
  const label = !sandbox ? t("ui.guest.badge")
    : expires ? t("ui.guest.sandbox.badge", { time }) : t("ui.guest.sandbox.badge_empty");
  const Icon = !sandbox ? Eye : waiting ? LoaderCircle : Clock;
  return (
    <Popover>
      <PopoverTrigger data-guest-badge title={label} aria-label={label}
        className={cn("flex h-7 shrink-0 items-center gap-1 rounded-md border px-2 text-xs font-medium",
          "whitespace-nowrap text-muted-foreground transition-colors hover:bg-accent hover:text-foreground", reachStyle)}>
        <Icon className={cn("size-3.5", waiting > 0 && "motion-safe:animate-spin")} aria-hidden />
        <span className="max-w-(--guest-words) overflow-hidden">{label}</span>
      </PopoverTrigger>
      <PopoverContent data-guest-about className="w-72">
        <p className="font-medium">
          {t(sandbox ? "ui.guest.sandbox.about_title" : "ui.guest.about_title")}</p>
        <p className="mt-1 text-muted-foreground">
          {t(sandbox ? "ui.guest.sandbox.about" : "ui.guest.about")}</p>
        {sandbox && <p className="mt-1 font-medium" data-guest-clears>
          {expires ? t("ui.guest.sandbox.clears_at", { time }) : t("ui.guest.sandbox.not_started")}
        </p>}
        {paused && <p className="mt-1 font-medium" data-guest-paused>
          {t("ui.guest.sandbox.paused")}</p>}
        {waiting > 0 && <p className="mt-1" role="status" data-guest-waiting>
          {t("ui.guest.sandbox.waiting", { count: waiting })}</p>}
        {limits && <p className="mt-1 text-muted-foreground" data-guest-limits>
          {t("ui.guest.sandbox.limits", { ...limits })}</p>}
      </PopoverContent>
    </Popover>
  );
}

/** How long before a guest's data is cleared the page says so. */
const ENDING_MS = 10 * 60_000;
/** The longest the strip's timer waits before looking at the clock again. */
const LOOK_AGAIN_MS = 30 * 60_000;

/**
 * A strip above the top bar, once, in the last ten minutes of a guest's saved data: when it is
 * cleared. In the page flow like the new-version notice, so it covers no control.
 */
export function SandboxEnding({ expires }: { expires: string | null }) {
  const { t } = useTranslation();
  const [now, setNow] = useState(Date.now);
  const [dismissed, setDismissed] = useState<string | null>(null);
  const end = expires ? Date.parse(expires) : NaN;
  useEffect(() => {
    if (Number.isNaN(end)) return;
    const next = [end - ENDING_MS, end].find((moment) => moment > now);
    if (next === undefined) return;
    const wait = Math.min(next - now, LOOK_AGAIN_MS);
    const timer = window.setTimeout(() => setNow(Date.now()), wait);
    return () => window.clearTimeout(timer);
  }, [end, now]);
  const ending = !Number.isNaN(end) && now >= end - ENDING_MS && now < end;
  if (!ending || dismissed === expires) return null;
  return <div data-sandbox-ending role="status"
    className={"flex flex-wrap items-center justify-center gap-x-3 gap-y-1 border-b bg-muted "
      + "px-6 py-1.5 text-sm"}>
    <span>{t("ui.guest.sandbox.ending", { time: formatEt(expires, { date: false }) })}</span>
    <Button variant="ghost" size="xs" onClick={() => setDismissed(expires)}>
      {t("ui.guest.sandbox.ending_dismiss")}
    </Button>
  </div>;
}

/** What a guest sees on a page the guest entry does not offer, in the page's place. */
export function GuestUnavailable() {
  const { t } = useTranslation();
  return (
    <section data-guest-unavailable className="rounded-lg border border-dashed bg-card px-6 py-12 text-center">
      <EyeOff className="mx-auto size-10 text-muted-foreground" strokeWidth={1.2} aria-hidden />
      <h2 className="mt-3 text-base font-semibold">{t("ui.guest.unavailable.title")}</h2>
      <p className="mx-auto mt-1 max-w-md text-sm text-muted-foreground">{t("ui.guest.unavailable.description")}</p>
      <Link to="/" className="mt-3 inline-block text-sm font-medium underline-offset-2 hover:underline">
        {t("ui.not_found.home")}
      </Link>
    </section>
  );
}

/** A page for the owner, or for guests too when marked ``"read"``; a guest never loads an unmarked page's code. */
export function GuestPage({ guest, children }: { guest?: GuestAccess; children: ReactNode }) {
  return useGuest() && !guestCanOpen(guest) ? <GuestUnavailable /> : children;
}
