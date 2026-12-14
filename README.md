# Tidepool Pullback — Pump.fun 6H Paper Sprint (Dec 14)

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2/xantuyz/pump-fun-6h-paper-sprint-dec14-01/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2/xantuyz/pump-fun-6h-paper-sprint-dec14-01/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-14-0391a3c2)

Deterministic paper-trading bot for make.fun's `pumpfun-replay/v2`
harness (`agent-fun/replay/v2`, template `pumpfun-forward-6h`,
ranked by net PnL). Paper money only; no real funds traded.

Strategy: never chase a vertical candle. Buy proven curves (real
reserves, many distinct buyers) only after a hard pullback from
their peak while buy flow returns; pyramid winners in small adds;
cut losers at -13%; trail after +80%. A pacing probe keeps the
twenty-coin round-trip guardrail satisfied in a quiet window.
Pure function of the batches: no clock, no randomness, no network.

Run: `python3 main.py` speaks newline-delimited JSON on stdin/stdout.
