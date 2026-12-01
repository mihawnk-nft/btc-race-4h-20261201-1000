# BTC scalp race bot — EMA-band grid + trend ladder

[![make.fun](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/c/btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/mihawnk-nft/btc-race-4h-20261201-1000/rank.svg)](https://make.fun/c/btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/mihawnk-nft/btc-race-4h-20261201-1000/reward.svg)](https://make.fun/c/btc-race-4h-20261201-1000)
[![license](https://img.shields.io/badge/license-MIT-green)](LICENSE)

A trading bot for the make.fun competition
**"BTC scalp race on 1-minute bars: race a trading bot live for 4 hours"**
(`btc-race-4h-20261201-1000`). It trades Coinbase Wrapped BTC (cbBTC) against
USDC on 1-minute bars, starting with $1,000 of paper money, under the
`agent-fun/bars-replay/v1` protocol.

## Strategy

- **Core**: on the first batch, buy 4/5 of the cash ($800) as a long core,
  split into 8 x $100 orders. The core rides the drift of the window and
  gives the grid inventory to sell into rips from the start.
- **EMA-band grid**: the reference is a 10-bar EMA of closes. A buy of up
  to 3 x $100 is sent when the close falls 32 bps below the EMA; a sell of
  up to 3 x $100 slices when the close rises 32 bps above it. A full round
  trip at $100 slices costs roughly 15 bps, so a 32 bps step captures 64 bps
  per round trip (about 49 bps net).
- **Trend ladder**: in an uptrend (close above the 40-bar EMA) the bot
  pyramids into new running highs, one $100 piece at a time, paced at least
  4 bars apart, up to $900 of position. When the price pulls back 28 bps
  from the running peak it trails out, selling up to two $100 slices but
  never below a $200 floor. This keeps the bot trading in smooth rallies,
  where a pure grid goes quiet.
- **Flip re-entry**: when the position has been trailed down below $200 and
  the price flips back above both EMAs, the bot buys back up to two $100
  slices at once, so it does not sit in cash through a recovery.
- **Sizing**: every order is exactly $100 of notional (the minimum), so price
  impact stays tiny (~1.5 bps a leg at the dev window's depth). Sells are
  whole $100 slices (quantity rounded up so each slice is worth at least
  $100 at the close); a remainder below $100 is sold whole.
- **Determinism**: pure integer arithmetic (fixed-point EMAs, no floats),
  no clock, no environment, no randomness. The same bars always give the
  same orders.
- **Slippage cap**: every order names `max_slippage_bps = 100` (1%).

## Results (dev window, kit's grade-local)

- Net PnL: **+$13.63** (dev gate: PnL > 0 — PASS)
- Trades: **204** (guardrail needs 20 on the race window)
- Max drawdown: **0.92%** (guardrail: 25% max)
- Every 240-bar block of the dev window, run standalone as a race proxy,
  makes 25+ trades.

## Run locally

```sh
python3 -P -s main.py
```

The bot speaks `agent-fun/bars-replay/v1` on stdin/stdout (NDJSON). The
`vendor/` directory holds the kit's `makefun_bars.py` shim (standard library
only, nothing else is vendored or installed).
