import { useState } from "react";
import { AnswerBox } from "@/components/ai/AnswerBox";
import { placeIssues } from "@/lib/pastedJson";
import { Case, useText } from "../Case";

const ANSWER = `\`\`\`json
{"events": [
  {"ticker": "SAMP", "date": "2026-10-28", "session": "after_close",
   "context": [{"date": "2026-10-20", "url": "example"}]},
  {"ticker": "SAMP", "date": "28.7.2026", "session": "after_close"}
]}
\`\`\``;

export default function AnswerBoxExample() {
  const say = useText("AnswerBox");
  const [text, setText] = useState(ANSWER);
  const found = placeIssues(text, [
    { index: 1, field: "context[1].url", message: say("url") },
    { index: 2, field: "date", message: say("date") },
    { index: null, field: null, message: say("whole") },
  ]);
  return (
    <>
      <Case name={say("errors")} className="items-stretch">
        <AnswerBox label={say("label")} value={text} onValue={setText} errors={found} />
      </Case>
      <Case name={say("warnings")} className="items-stretch">
        <AnswerBox label={say("label")} value={text} onValue={setText} warnings={found.slice(0, 1)}>
          <p className="text-table">{say("passed")}</p>
        </AnswerBox>
      </Case>
      <Case name={say("empty")} className="items-stretch">
        <AnswerBox label={say("label")} value="" onValue={() => undefined} placeholder={'{"events": […]}'} />
      </Case>
      <Case name={say("checking")} className="items-stretch">
        <AnswerBox label={say("label")} value={ANSWER} onValue={() => undefined} checking rows={3} />
      </Case>
      <Case name={say("failed")} className="items-stretch">
        <AnswerBox label={say("label")} value={ANSWER} onValue={() => undefined} rows={3}
          error={new Error(say("offline"))} onRetry={() => undefined} />
      </Case>
    </>
  );
}
