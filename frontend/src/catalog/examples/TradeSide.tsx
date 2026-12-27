import { TradeSide } from "@/components/ui/trade-side";
import { Case, useText } from "../Case";

export default function TradeSides() {
  const say = useText("TradeSide");
  return (
    <>
      <Case name={say("sides")} className="text-table">
        <TradeSide side="buy" />
        <TradeSide side="sell" />
        <TradeSide side={null}>{say("gift")}</TradeSide>
      </Case>
      <Case name={say("words")} className="text-table">
        <TradeSide side="sell">{say("exercise")}</TradeSide>
      </Case>
      <Case name={say("mark")} className="text-table">
        <TradeSide side="buy" markOnly />
        <TradeSide side="sell" markOnly />
      </Case>
    </>
  );
}
