import { OverviewLayout } from "@/components/layout/overview-layout";
import { Cell, Cells } from "@/components/layout/cells";
import { PageHead } from "@/components/layout/page-head";
import { Card } from "@/components/ui/card";
import { SignedBars } from "@/components/ui/bars";
import { SignedValue } from "@/components/ui/signed-value";
import { Sparkline } from "@/components/ui/sparkline";
import { Tag } from "@/components/ui/tag";
import { path } from "../chartData";
import { useText } from "../Case";
import type { PageProps } from "../Stage";
import { Changes, Facts, TradeRows } from "../sample";

const more = { to: "/", state: undefined };
const Nothing = () => null;
const LINES = Array.from({ length: 6 }, (_, index) => path(index + 3, 40, 100, index % 2 ? -0.002 : 0.002));
const SECTORS = ["XLC", "XLE", "XLY", "XLK", "XLI", "XLP", "XLF", "XLB", "XLU", "XLRE", "XLV"]
  .map((name, index) => ({ key: name, name, value: 0.026 - index * 0.0037 }));

function Strip() {
  const say = useText("Pages");
  return (
    <ul className="no-scrollbar flex gap-5 overflow-x-auto">
      {["sp", "ndx", "rut", "vix", "tnx", "wti"].map((key, index) => (
        <li key={key} className="flex min-w-36 flex-1 items-center justify-between gap-2 text-caption">
          <span>
            <span className="block text-muted-foreground">{say(key)}</span>
            <span className="block text-body font-semibold tabular-nums">{(7066.17 / (index + 1)).toFixed(2)}</span>
            <SignedValue value={0.0092 - index / 250} as="ratio" />
          </span>
          <Sparkline values={LINES[index]} width={54} />
        </li>
      ))}
    </ul>
  );
}

function Lead() {
  const say = useText("Pages");
  return (
    <div className="grid gap-x-8 gap-y-3 page-wide:grid-cols-3">
      {["first", "flashes", "developing"].map((title, index) => (
        <section key={title} className="min-w-0">
          <h2 className="mb-1 text-block font-semibold">{say(title)}</h2>
          {[0, 1, 2].slice(index ? 1 : 0).map((line) => (
            <p key={line} className="py-1 text-body">{say(`headline.${line}`)}</p>
          ))}
        </section>
      ))}
    </div>
  );
}

/** `&without=columns`: any blocks in cells instead, two of which draw nothing. */
export default function OverviewPage({ has }: PageProps) {
  const say = useText("Pages");
  const head = <PageHead title={say("today")} time={say("close")} />;
  if (!has("columns")) return (
    <OverviewLayout head={head}>
      <Cells>
        <Cell span={5}><Card title={say("state")}><Facts rows={["jobs", "cpi", "earnings"]} /></Card></Cell>
        <Cell span={7}><Card title={say("levels")}><Facts rows={["high", "low"]} /></Card></Cell>
        {["next", "news", "sectors", "coming", "trades", "months"].map((key, index) => (
          <Cell key={key} span={4}>
            {index === 1 || index === 5 ? <Nothing />
              : <Card title={say(key)}><Facts rows={["news.0", "news.1", "news.2"]} /></Card>}
          </Cell>
        ))}
        <Cell span={8} from={1600}><Card title={say("filed")}><TradeRows count={6} /></Card></Cell>
        <Cell span={4}><Card title={say("coming")}><Facts rows={["jobs", "cpi", "earnings"]} /></Card></Cell>
      </Cells>
    </OverviewLayout>
  );
  return (
    <OverviewLayout
      head={head}
      strip={has("strip") && <Strip />}
      lead={has("lead") ? <Lead /> : <Nothing />}
      main={(
        <>
          {has("changes") && (
            <Card id="changed" title={say("changed")} note={say("changedNote")} scroll><Changes count={12} /></Card>
          )}
          <Card id="filed" title={say("filed")} note={say("filedNote")} scroll
            more={{ ...more, label: say("allMore") }}><TradeRows count={40} /></Card>
        </>
      )}
      side={has("side") ? (
        <>
          <Card id="sectors" title={say("sectors")} note={<Tag>{say("sp")}</Tag>} scroll={!has("cards")}>
            <SignedBars label={say("sectors")} rows={SECTORS} />
          </Card>
          {has("cards") && (
            <Card id="state" title={say("state")} note={say("stateNote")}><Facts rows={["high", "low"]} /></Card>
          )}
          {has("cards") && has("coming") && (
            <Card id="coming" title={say("coming")}><Facts rows={["jobs", "cpi", "earnings"]} /></Card>
          )}
        </>
      ) : <Nothing />}
    />
  );
}
