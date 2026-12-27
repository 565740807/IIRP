import { SignedValue } from "@/components/ui/signed-value";
import { Case, useText } from "../Case";

export default function SignedValues() {
  const say = useText("SignedValue");
  return (
    <>
      <Case name={say("percent")} className="text-table">
        <SignedValue value={3.21} /><SignedValue value={-0.84} />
      </Case>
      <Case name={say("ratio")} className="text-table">
        <SignedValue as="ratio" value={0.0123} digits={2} /><SignedValue as="ratio" value={-0.2} />
      </Case>
      <Case name={say("money")} className="text-table">
        <SignedValue as="money" value={20678630} /><SignedValue as="money" value={-1250000} currency="EUR" />
      </Case>
      <Case name={say("number")} className="text-table">
        <SignedValue as="number" value={12} digits={0} /><SignedValue as="number" value={-1.5} />
      </Case>
      <Case name={say("none")} className="text-table">
        <SignedValue value={0.001} /><SignedValue value={null} />
        <SignedValue value={2.4} plain />
      </Case>
      <Case name={say("large")} className="text-figure font-semibold">
        <SignedValue value={3.21} /><SignedValue value={-0.84} />
      </Case>
    </>
  );
}
