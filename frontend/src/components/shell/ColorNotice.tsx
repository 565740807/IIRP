import { useEffect, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { client, unwrap } from "@/lib/api-client";
import { DISPLAY_KEY, useDisplaySettings } from "@/lib/display";
import { setColorChoice } from "@/lib/colors";
import { Button } from "@/components/ui/button";

const SEEN = "iirp.colors.notice-seen";
function noticeSeen() {
  try { return localStorage.getItem(SEEN) === "1"; }
  catch { return false; }
}

/** Offer the accessible preset only after the instance confirms its default colors. */
export function ColorNotice() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const display = useDisplaySettings();
  const [seen, setSeen] = useState(noticeSeen);
  const dismiss = () => {
    setSeen(true);
    try { localStorage.setItem(SEEN, "1"); }
    catch { /* Dismissed for this visit when storage is unavailable. */ }
  };
  const save = useMutation({
    mutationFn: () => unwrap(client.PUT("/api/v1/display", {
      body: { colors: { ...display.data!.colors, preset: "colorblind" } },
    })),
    onSuccess: (data) => {
      queryClient.setQueryData(DISPLAY_KEY, data);
      setColorChoice(data.colors);
      dismiss();
    },
  });
  const show = !seen && display.isFetchedAfterMount && !display.isFetching
    && !display.isError && display.data?.colors.preset === "us";
  useEffect(() => {
    if (!show) return;
    try { localStorage.setItem(SEEN, "1"); }
    catch { /* The current visit still allows dismissal when storage is unavailable. */ }
  }, [show]);
  if (!show) return null;
  // A strip above the top bar, in the page flow like the new-version notice: it moves the
  // page down instead of covering its controls, and it never takes the focus.
  return <div data-color-notice
    className={"flex flex-wrap items-center justify-center gap-x-3 gap-y-1 border-b bg-muted "
      + "px-6 py-1.5 text-sm"}>
    <span>{t("ui.color_notice.hint")}</span>
    <Button size="xs" variant="outline" disabled={save.isPending} onClick={() => save.mutate()}>
      {t("ui.color_notice.switch")}
    </Button>
    <Button variant="ghost" size="xs" disabled={save.isPending} onClick={dismiss}>
      {t("ui.color_notice.dismiss")}
    </Button>
    {save.error && <p role="alert" className="w-full text-center text-down">
      {save.error.message}
    </p>}
  </div>;
}
