import { useState } from "react";
import { SettingsLayout } from "@/components/layout/settings-layout";
import { PageHead } from "@/components/layout/page-head";
import { Card } from "@/components/ui/card";
import { Field } from "@/components/ui/field";
import { Segmented } from "@/components/ui/segmented";
import { Switch } from "@/components/ui/switch";
import { useText } from "../Case";
import type { PageProps } from "../Stage";
import { Facts } from "../sample";

const GROUPS = {
  mine: ["display", "notify", "strip", "quick"],
  data: ["status", "auto", "tasks", "supplement", "prices", "filings"],
  manage: ["guests", "requests", "diagnostics"],
};
const CHOICES = { colors: ["blue", "green"], theme: ["light", "dark"], rows: ["tight", "loose"] };

export default function SettingsPage({ has }: PageProps) {
  const say = useText("Pages");
  const [chosen, setChosen] = useState<Record<string, string>>({ colors: "blue", theme: "light", rows: "tight" });
  const [on, setOn] = useState(true);
  return (
    <SettingsLayout label={say("settings")} current={has("first") ? "display" : "diagnostics"}
      head={<PageHead title={say("settings")} note={say("settingsNote")} />}
      groups={Object.entries(GROUPS).map(([group, items]) => ({
        label: say(group),
        items: items.map((key) => ({ key, label: say(key), to: `?tab=${key}`,
          mark: key === "status" && say("failed") })),
      }))}>
      <Card title={say("display")}>
        <div className="flex flex-col divide-y *:py-2.5">
          {Object.entries(CHOICES).map(([key, options]) => (
            <Field key={key} name={say(key)} note={key === "theme" ? undefined : say(`${key}Note`)}>
              <Segmented value={chosen[key]} onValue={(value) => setChosen({ ...chosen, [key]: value })}
                options={options.map((value) => ({ value, label: say(value) }))} />
            </Field>
          ))}
          <Field name={say("notify")}><Switch checked={on} onChecked={setOn} /></Field>
        </div>
      </Card>
      {!has("short") && ["trades", "news", "next"].map((key) => (
        <Card key={key} title={say(key)}><Facts rows={["news.0", "news.1", "news.2", "news.3"]} /></Card>
      ))}
    </SettingsLayout>
  );
}
