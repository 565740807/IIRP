import { Sparkline } from "@/components/ui/sparkline";
import { path } from "../chartData";
import { Case, useText } from "../Case";

export default function SparklineExample() {
  const say = useText("Sparkline");
  const rising = path(2, 40, 100, 0.004);
  const falling = path(4, 40, 100, -0.004);
  return (
    <>
      <Case name={say("ways")}>
        <Sparkline values={rising} width={54} label={say("rising")} />
        <Sparkline values={falling} width={54} label={say("falling")} />
        <Sparkline values={rising} width={54} tone="muted" label={say("gray")} />
      </Case>
      <Case name={say("few")}>
        <Sparkline values={[5, 5, 5, 5]} width={54} label={say("flat")} />
        <Sparkline values={["10", null, "12", "11"]} width={54} label={say("gap")} />
        <Sparkline values={[]} width={54} label={say("none")} />
      </Case>
      <Case name={say("fill")}><Sparkline values={rising} height={48} /></Case>
    </>
  );
}
