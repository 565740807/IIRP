import { Article, type ArticlePart } from "@/components/ui/article";
import { Card } from "@/components/ui/card";
import { Tag } from "@/components/ui/tag";
import { Case, useText } from "../Case";

export default function ArticleExample() {
  const say = useText("Article");
  const text = (id: string): ArticlePart => ({ id, title: say(id), body: `${say(`${id}.text`)}\n\n${say("more")}` });
  const parts = [text("market"), text("rates"), text("sectors"), { ...text("companies"), count: 24 }, text("next")];
  const head = {
    title: say("title"), lead: say("lead"), points: { title: say("points"), lines: [say("point.1"), say("point.2")] },
    meta: <><span>{say("meta")}</span><Tag tone="doubt">{say("mark")}</Tag></>,
  };
  return (
    <>
      <Case name={say("boxed")} wide>
        <Card title={say("block")} id="catalog-article" scroll className="h-128 w-full max-w-xl">
          <Article {...head} parts={parts} contents={say("contents")} boxed />
        </Card>
      </Case>
      <Case name={say("beside")} wide>
        <Card title={say("block")} className="w-full">
          <Article {...head} parts={parts} contents={say("contents")}
            aside={<p className="text-table text-muted-foreground">{say("aside")}</p>} />
        </Card>
      </Case>
      <Case name={say("short")} wide>
        <Card title={say("block")} className="w-full"><Article parts={[text("market")]} /></Card>
      </Case>
    </>
  );
}
