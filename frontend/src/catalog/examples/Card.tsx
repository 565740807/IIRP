import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { LargeView } from "@/components/ui/large-view";
import { ReadState } from "@/components/ui/read-state";
import { answered, failed, waiting } from "../reads";
import { Case, useText } from "../Case";

export default function CardExample() {
  const say = useText("Card");
  const [large, setLarge] = useState(false);
  const lines = Array.from({ length: 24 }, (_, line) => (
    <p key={line} className="border-b py-1.5 text-table">{line + 1} · {say("row")}</p>
  ));
  const body = <p className="text-body">{say("body")}</p>;
  const block = "w-full";
  const state = "h-56 w-full";
  return (
    <>
      <Case name={say("plain")}>
        <Card className={block} title={say("title")} note={say("note")} info={say("info")}>{body}</Card>
      </Case>
      <Case name={say("full")}>
        <Card className={block} id="catalog-card" title={say("title")} updating
          actions={<Button size="control" variant="secondary">{say("action")}</Button>}
          more={{ to: "/insiders", label: say("all") }}>{body}</Card>
      </Case>
      <Case name={say("unlinked")}>
        <Card className={block} level={3} title={say("title")} more={{ to: null, label: say("all") }}>{body}</Card>
      </Case>
      <Case name={say("parts")}>
        <Card className={block} title={say("title")}>
          <Card plain level={3} title={say("note")}>{body}</Card>
          <Card plain level={3} title={say("action")} more={{ to: "/insiders", label: say("all") }}>{body}</Card>
        </Card>
      </Case>
      <Case name={say("long")}>
        <Card className={block} title={say("long.title")} note={say("long.note")} updating zoom
          actions={<Button size="control" variant="secondary">{say("action")}</Button>}
          more={{ to: "/insiders", label: say("all") }}>{body}</Card>
      </Case>
      <Case name={say("scroll")}>
        <Card className={state} id="catalog-scroll" title={say("title")} scroll zoom zoomOnClick>{lines}</Card>
      </Case>
      <Case name={say("own")}>
        <Card className={state} title={say("title")} onZoom={() => setLarge(true)}>{body}</Card>
        <LargeView open={large} onOpenChange={setLarge} title={say("title")}>{lines}</LargeView>
      </Case>
      <Case name={say("loading")}>
        <Card className={state} title={say("title")} scroll>
          <ReadState read={waiting()} fill>{() => body}</ReadState>
        </Card>
      </Case>
      <Case name={say("empty")}>
        <Card className={state} title={say("title")} scroll>
          <ReadState read={answered([])} fill empty={() => ({ title: say("empty.title"), reason: say("empty.reason") })}>
            {() => body}</ReadState>
        </Card>
      </Case>
      <Case name={say("failed")}>
        <Card className={state} title={say("title")} scroll>
          <ReadState read={failed(say("failed.reason"))} fill>{() => body}</ReadState>
        </Card>
      </Case>
    </>
  );
}
