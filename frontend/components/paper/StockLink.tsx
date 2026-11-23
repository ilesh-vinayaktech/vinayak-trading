import Link from "next/link";

/** A stock's symbol that opens its detail page (chart, levels, fundamentals). Plain text when the stock has no id of ours. */
export function StockLink({ symbol, id }: { symbol: string; id: number | null | undefined }) {
  if (id === null || id === undefined) return <span className="font-medium">{symbol}</span>;
  return <Link href={`/data/instruments?id=${id}`} className="font-medium text-brand hover:underline" aria-label={`Open ${symbol}`}>{symbol}</Link>;
}
