/** The built-in rules the chart offers that a paper account can also run. `name` is what the saved copy is called (the server saves it on first use); `label` is the chart dropdown's text. */
export const BUILTIN_STRATEGIES = [
  { kind: "trend_pullback", name: "Trend pullback v2", label: "Trend pullback v2 (strong stocks, hold until strong sell)" },
  { kind: "trend_ride", name: "Trend ride v2", label: "Trend ride v2 (strong breakouts, hold until strong sell)" },
  { kind: "breakout_ride", name: "Breakout ride v1 (frozen)", label: "Breakout ride v1 (frozen: fresh 20-day breakout, hold until strong sell)" },
] as const;
/** The rise-odds basket is a chart signal of its own (one entry in the chart) and a built-in rule for paper trading. */
export const PAPER_BUILTINS = [...BUILTIN_STRATEGIES.map((b) => ({ kind: b.kind as string, name: b.name })), { kind: "rise_tilt", name: "Rise odds basket (frozen rule D)" }];
export const SAVED_BUILTIN_NAMES = new Set(PAPER_BUILTINS.map((b) => b.name)); // a saved copy of a built-in rule is not offered twice in the chart
