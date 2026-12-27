import { Button } from "@/components/ui/button";
import { Notice, QuoteNotice } from "@/components/ui/notice";
import { ReadState, type Read } from "@/components/ui/read-state";
import { answered, failed, waiting } from "../reads";
import { Case, useText } from "../Case";

export default function StatesExample() {
  const say = useText("States");
  const state = (name: string, read: Read<string>, props = {}) => (
    <Case name={say(name)} className="flex-col items-stretch">
      <ReadState read={read} {...props}>{(data) => <p className="text-body">{data}</p>}</ReadState>
    </Case>
  );
  return (
    <>
      <Case name={say("quotes")} wide className="flex-col items-stretch">
        <QuoteNotice kind="delayed" minutes={25} asOf={say("at")} onRefresh={() => undefined} />
        <QuoteNotice kind="delayed" asOf={say("at")} />
        <QuoteNotice kind="closed" day={say("day")} next={say("next")} />
        <QuoteNotice kind="closed" day={say("day")} />
        <Notice title={say("notice")} action={<Button size="control" variant="outline">{say("open")}</Button>}>
          {say("notice.text")}</Notice>
      </Case>
      {state("lines", waiting())}
      {state("list", waiting(), { skeleton: "list" })}
      {state("chart", waiting(), { skeleton: "chart" })}
      {state("empty", answered(""), { empty: () => ({ title: say("empty.title"), reason: say("empty.reason"),
        action: <Button size="control" variant="outline">{say("open")}</Button> }) })}
      {state("failed", failed(say("failed.reason")))}
      {state("stale", failed(say("failed.reason"), say("content")))}
      {state("content", answered(say("content")))}
    </>
  );
}
