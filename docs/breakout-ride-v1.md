# Breakout ride v1: frozen 2026-11-21

Owner decision (2026-11-21): freeze the fresh-breakout rule alone, 10 slots as the primary paper-trading setting, 20 slots allowed.
Code: `src/algo/strategies/breakout_ride.py` (`FROZEN` is pinned by `tests/unit/strategies/test_breakout_ride.py`). Id `breakout_ride`, version 1.

## Frozen rules (changing any of them is a NEW strategy id, not an edit)
| Part | Rule |
|---|---|
| Universe | point-in-time members of the chosen index on the decision day |
| Ready | a bar today and 252 sessions of history; over 5% unready stops the run (`DataNotReady`) |
| Entry | ready, not held, not cooling, and today's close above the highest close of the previous 20 sessions |
| Order when more qualify than there are free slots | 126-session return, highest first (ties: lower instrument id) |
| Exit | left the universe, or a strong sell signal: 3 closes under the 50-day EMA, or a close at or under the 22-session high minus 4 x ATR14. A merely weak held stock is kept |
| Cooldown | no re-entry for 20 sessions after a strong sell signal |
| Sizing | `max_positions` slots (10 or 20), equal weight, decided after the close, filled at the next open |
| Costs assumed | the platform's cost schedule plus slippage, about 0.40% a round trip at Rs 20,000 a trade |

The only setting is `max_positions` (10 primary, 20 allowed).

## Why this and not trend ride v2
`scripts/study_trend_ride_ablation.py` (16 on/off combinations of uptrend, near the 252-session high, top-20% momentum and the fresh breakout; logs in `data/research/baselines/trend_ride_ablation_n10_2026-11-21.log` and `_n20_`): the fresh breakout is the only component that consistently helps (+0.65 Calmar at 10 slots, +0.29 at 20, better in 8 of 8 settings). The strong-stock tests add little or nothing; the gate without the breakout was worse than no filter at 10 slots.

## Development evidence (2020-2024, equal-weight liquid-stock index +41.3% / Calmar 0.99)
| Slots | Net CAGR | Max drawdown | Calmar |
|---|---|---|---|
| 10 (primary) | +45.4% | -34.8% | 1.30 |
| 20 | +35.9% | -26.1% | 1.38 |

Per year at 10 slots 2020-24: +53, +131, -12, +67, +22 (%). Weaker than trend ride v2 in return at 10 slots (+54.5%) and similar in drawdown.

## What is NOT known
- It has not been run on 2025-26. Trend ride v2 (the same family) was, and missed its pass rule, so the only untouched evidence is forward paper trading from 2026-11-21.
- The result is one development period; at 20 slots trend ride v2 fell below the index, and no market state (Nifty vs 200 DMA, trend, breadth, volatility) was found to predict performance.
- Do not adjust the rules against paper results. A change is a new strategy id and a new evidence clock.
