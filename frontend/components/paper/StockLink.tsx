import { HeartButton } from "@/components/market/HeartButton";
import Link from "next/link";

/** A stock's symbol that opens its detail page (chart, levels, fundamentals). Plain text when the stock has no id of ours. */
export function StockLink({ symbol, id }: { symbol: string; id: number | null | undefined }) {
  if (id === null || id === undefined) return <span className="font-medium" title="Not in our instrument list, so there is no detail page">{symbol}</span>;
  return (
    <span className="inline-flex items-center gap-1">
      <HeartButton symbol={symbol} id={id} />
      <Link href={`/data/instruments?id=${id}`} className="font-medium text-brand hover:underline" aria-label={`Open ${symbol}`}>{symbol}</Link>
    </span>
  );
}
