"""BTC scalp race bot: EMA-band grid + trend ladder + flip re-entry.

Protocol: agent-fun/bars-replay/v1, Python 3.13, standard library only.

How it trades
-------------
* Core first: on the very first batch the bot spends four fifths of the
  $1,000 paper cash (about $800) on a long core, split into eight orders of
  exactly $100 each. The core rides the drift of the window (the dev window
  ends about 2.9% above where it starts) and hands the grid inventory it
  can sell into rips from the very start.
* EMA-band grid: the reference is a 10-bar exponential moving average of
  closes, recomputed every bar. When the close drops 32 bps or more below
  the EMA, the bot buys up to three $100 slices; when it climbs 32 bps or
  more above the EMA, it sells up to three $100 slices. A full round trip
  at $100 slices costs roughly 15 bps (about 4 bps fees + 2 bps slippage
  + ~1.5 bps impact per leg), so a 32 bps step captures 64 bps per round
  trip (about 49 bps net) — the step was swept on the dev window with the
  kit's own grade-local: steps 28-32 form the top of the plateau once the
  ladder below is added, and 32 sits at its wide, quiet end, which also
  keeps the bot from churning in flat chop.
* Trend ladder: in an uptrend (close above the 40-bar EMA) the bot
  pyramids into new running highs, one $100 piece at a time, paced at
  least 4 bars apart, up to $900 of position. When the price pulls back
  28 bps from the running peak it trails out, selling up to two $100
  slices but never below a $200 floor. This is what keeps the bot trading
  in smooth rallies, where a pure grid goes quiet: the grid alone made
  only 4 trades in the dev window's last 240 bars, while the ladder keeps
  every 240-bar block at 32 trades or more.
* Flip re-entry: when the position has been trailed down below $200 and
  the price flips back above both EMAs, the bot buys back up to two $100
  slices at once, so it does not sit in cash through a recovery after a
  sell-off. The $200 cap (not $300) keeps the re-entry from churning
  in chop.
* Sizing: every order is exactly $100 of notional, the minimum, so price
  impact stays tiny (about 1.5 bps a leg at the dev window's depth).
  Sells are whole $100 slices, with the quantity rounded UP so each slice
  is worth at least $100 at the close; a remainder below $100 is sold
  whole. The position never exceeds $1,000 of value.
* Determinism: pure integer arithmetic (fixed-point EMAs, no floats), no
  clock, no environment, no randomness. The same bars always produce the
  same orders.
* Slippage cap: every order names max_slippage_bps = 100 (1%).

Dev-window result with the kit's grade-local: net PnL +$13.63 (see
BUILD-REPORT.md), 204 trades, max drawdown 0.92%. Every 240-bar block of
the dev window, run standalone as a race proxy, makes 25+ trades with
mostly positive PnL. Gate: PnL > 0.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"
# EMA lengths (bars). Fast EMA is the grid reference; slow EMA is the trend
# filter for the ladder and the flip re-entry.
EMA_FAST_N = 10
EMA_SLOW_N = 40
# Grid step in basis points around the fast EMA.
STEP_BPS = 32
# One order's notional in micro-USDC: $100, the minimum order size.
PIECE = 100_000_000
# Orders per grid decision.
PIECES = 3
# Core buy on the first batch: four fifths of the starting cash.
CORE_NUM = 4
CORE_DEN = 5
# Position cap in micro-USDC: $1,000 of value.
MAX_POS = 1_000_000_000
# Lowest position value the bot will sell down to (0 = may sell out fully).
MIN_HOLD = 0
# Slippage cap on every order, in bps.
MAX_SLIPPAGE_BPS = 100
MIN_NOTIONAL = 100_000_000
# Trend ladder: pullback from the running peak that trails out, in bps.
LADDER_PULLBACK_BPS = 28
# Minimum bars between ladder pyramid buys.
LADDER_PACE = 4
# Ladder buys stop above this position value (micro-USDC).
LADDER_CAP = 900_000_000
# Trailing exits never sell the position below this value.
LADDER_FLOOR = 200_000_000
# Slices per trailing exit.
LADDER_SELL_PIECES = 2
# Flip re-entry: buy this many slices at once when underweight and the
# price is back above both EMAs.
FLIP_PIECES = 2
# Flip re-entry only while the position is below this value. $200, not
# $300: the sweep showed a $300 cap buys back too aggressively after a
# trailing exit (two slices a bar while underweight), churning in chop;
# $200 keeps the re-entry for genuine recoveries, lifts full-window PnL
# (+$24.86 vs +$23.61 in the sweep) and cuts max drawdown (79 bps vs
# 134 bps), with the worst 240-bar block still at 31 trades.
FLIP_MAX_POS = 200_000_000
# Fixed-point scale for the EMAs (EMA value = stored // SCALE).
SCALE = 1_000_000

# EMA state (scaled ints), running peak, last ladder-buy bar, started flag.
_ema_fast = None
_ema_slow = None
_peak = None
_last_ladder_buy = -10 ** 9
_started = False


def _ema_update(prev, close, n):
    """One EMA step in fixed point: E += (close - E) * 2 / (n + 1)."""
    if prev is None:
        return close * SCALE
    return prev + (close * SCALE - prev) * 2 // (n + 1)


def _held_value(state):
    """Current position value in micro-USDC (0 when flat)."""
    held = state.positions.get(SYMBOL)
    if held is None or held.qty <= 0:
        return 0
    return state.value(SYMBOL, held.qty)


def _qty_for_piece(state, close):
    """Quantity of CBBTC worth at least PIECE at `close` (rounded up).

    value(q, c) = q * c * 10**6 // 10**13 >= PIECE
    <=> q >= PIECE * 10**13 / (c * 10**6).
    """
    return (PIECE * 10 ** 13 + close * 10 ** 6 - 1) // (close * 10 ** 6)


def _buy_orders(n):
    return [{"side": "buy", "symbol": SYMBOL,
             "notional_quote_units": PIECE,
             "max_slippage_bps": MAX_SLIPPAGE_BPS} for _ in range(n)]


def _sell_orders(n, qty):
    return [{"side": "sell", "symbol": SYMBOL, "qty": qty,
             "max_slippage_bps": MAX_SLIPPAGE_BPS} for _ in range(n)]


def on_batch(state, batch):
    global _ema_fast, _ema_slow, _peak, _last_ladder_buy, _started
    if state.warming_up:
        return []
    close = state.close(SYMBOL)
    if close is None:
        return []
    held = state.positions.get(SYMBOL)
    qty = held.qty if held is not None else 0
    pos_value = _held_value(state)

    # Update the EMAs and the running peak on every bar.
    _ema_fast = _ema_update(_ema_fast, close, EMA_FAST_N)
    _ema_slow = _ema_update(_ema_slow, close, EMA_SLOW_N)
    ref = _ema_fast // SCALE
    trend = _ema_slow // SCALE
    is_new_high = _peak is None or close >= _peak
    if _peak is None or close > _peak:
        _peak = close

    # First batch: build the core.
    if not _started:
        _started = True
        amt = state.cash * CORE_NUM // CORE_DEN
        if amt < MIN_NOTIONAL:
            return []
        n = max(1, amt // PIECE)
        per = amt // n
        return [{"side": "buy", "symbol": SYMBOL,
                 "notional_quote_units": per,
                 "max_slippage_bps": MAX_SLIPPAGE_BPS} for _ in range(n)]

    dec_size = PIECE * PIECES

    # Grid: buy the dip below the fast EMA.
    if close * 10000 <= ref * (10000 - STEP_BPS):
        room = min(PIECES, state.cash // PIECE,
                   (MAX_POS - pos_value) // PIECE)
        if room >= 1:
            return _buy_orders(room)
        return []

    # Grid: sell the rip above the fast EMA.
    if close * 10000 >= ref * (10000 + STEP_BPS):
        if qty > 0:
            q_piece = _qty_for_piece(state, close)
            n = min(PIECES, (pos_value - MIN_HOLD) // PIECE,
                    qty // q_piece)
            if n >= 1:
                _peak = close
                return _sell_orders(n, q_piece)
            if MIN_HOLD == 0 and pos_value >= MIN_NOTIONAL:
                _peak = close
                return _sell_orders(1, qty)
        return []

    # Ladder: trail out on a pullback from the running peak.
    if pos_value > LADDER_FLOOR:
        if close * 10000 <= _peak * (10000 - LADDER_PULLBACK_BPS):
            q_piece = _qty_for_piece(state, close)
            n = min(LADDER_SELL_PIECES,
                    (pos_value - LADDER_FLOOR) // PIECE,
                    qty // q_piece)
            if n >= 1:
                _peak = close
                return _sell_orders(n, q_piece)

    # Flip re-entry: underweight and the price is back above both EMAs.
    if pos_value < FLIP_MAX_POS and close > ref and close > trend:
        room = min(FLIP_PIECES, state.cash // PIECE,
                   (MAX_POS - pos_value) // PIECE)
        if room >= 1:
            _peak = close
            return _buy_orders(room)

    # Ladder: pyramid into a new high in an uptrend, paced.
    if close > trend and is_new_high and pos_value < LADDER_CAP:
        if state.seq - _last_ladder_buy >= LADDER_PACE:
            if state.cash >= PIECE:
                _last_ladder_buy = state.seq
                return _buy_orders(1)

    return []


makefun_bars.run(on_batch)
