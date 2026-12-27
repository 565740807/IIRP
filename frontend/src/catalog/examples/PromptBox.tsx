import { useState } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { PromptBox, type PromptLanguage } from "@/components/ai/PromptBox";
import { Case, useText } from "../Case";

const queries = new QueryClient();

export default function PromptBoxExample() {
  const say = useText("PromptBox");
  const [language, setLanguage] = useState<PromptLanguage>("en");
  const shared = { title: say("title"), text: say("filled"), language, onLanguage: setLanguage,
    placeholders: say("placeholders"), changedNote: say("changed.note") };
  const template = { text: say("template"), is_default: true };
  const own = { ...template, is_default: false, updated_at: "2026-12-20T18:00:00Z" };
  const done = () => Promise.resolve();
  return (
    <QueryClientProvider client={queries}>
      <Case name={say("edit")}>
        <PromptBox {...shared} name="catalog.edit" template={own} onSave={done} onReset={done} />
      </Case>
      <Case name={say("read")}><PromptBox {...shared} name="catalog.read" template={template} /></Case>
      <Case name={say("missing")}>
        <PromptBox {...shared} name="catalog.missing" ready={false} template={template} onSave={done} onReset={done} />
      </Case>
      <Case name={say("changed")}>
        <PromptBox {...shared} name="catalog.changed" onSave={done} onReset={done}
          template={{ ...own, default_changed: true }}
          batch={{ batch: 2, batches: 9, rule: say("rule"), onTurn: () => undefined }} />
      </Case>
    </QueryClientProvider>
  );
}
