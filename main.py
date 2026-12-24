"""Solana 1H Bar Paper Sprint (Dec 23) — trend-following paper-trading bot.

Protocol: agent-fun/bars-replay/v1 (stdin/stdout NDJSON via the vendored
sdk/makefun_bars.py, copied to vendor/). Long only, no leverage,
deterministic, stdlib only, no network, no randomness, no clock reads.

Strategy — dual EMA 6/18 with momentum confirmation:
  * Entry on a bar's close when EMA(6) sits above EMA(18) and widening,
    the 6-hour return exceeds +1.5%, and the fast-slow gap exceeds 0.3%
    of the slow EMA (level entry, not cross-only: crosses are rare in a
    one-way window and the guardrail needs at least 8 trades). A bar with
    zero volume signals nothing.
  * Exit the whole position when EMA(18) crosses back above EMA(6) (signal
    held while it stays above), or the position is worth >= 10% over its
    cost (take-profit), or <= 3% under its cost (stop-loss, measured on the
    value/cost ratio in quote units, so no price-scale rescaling is needed).
  * Sizing: 8% of equity per entry, capped by max_weight_bps and by cash;
    never below min_notional_quote_units. At most max_open_positions.
  * Cooldown: 3 bars after a sell before re-entering the same symbol.
  * Drawdown guard: no new entries while equity is more than 12% below
    its running peak.
  * Sells first, then buys in universe order, at most max_orders_per_bar.
    Slippage capped at 100 bps (1%) past the decision close.

Tuning (dev window, 136 bars/symbol, measured 24 Dec 2026 — the Dec 23 dev
window is byte-identical to Dec 22's, same frozen cut):
  * Momentum +1.5% (base): PnL -$61.13, 18 trades, max DD 1.06%.
  * Momentum +2.0%: PnL -$42.72, 13 trades — better PnL but only ~7
    trades scaled to the 72-bar final window, below the 8-trade
    guardrail, so REJECTED. Same for +2.5% (-$41.69, 11 trades).
  * Take-profit 10/15% and stop-loss 2/3/5% are inert on dev: exits are
    cross-driven, the TP/SL ratios never trigger first. Dropping the
    gap-widening requirement is likewise inert (same 18 trades).
  * Kept the base config: the 18-trade buffer (~9.5 scaled to 72 bars)
    protects the guardrail, and the margin over buy-and-hold is +$812.09
    (buy-and-hold -$873.22 on the same window).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

from makefun_bars import run

FAST_SPAN = 6
SLOW_SPAN = 18
MOMENTUM_BARS = 6
MOMENTUM_MIN_BPS = 150         # 6h return must exceed +1.5%
GAP_MIN_BPS = 30               # fast-slow gap must exceed 0.3% of slow EMA
TAKE_PROFIT_NUM = 11           # value >= 11/10 of cost (+10%)
TAKE_PROFIT_DEN = 10
STOP_LOSS_NUM = 97             # value <= 97/100 of cost (-3%)
STOP_LOSS_DEN = 100
STAKE_BPS = 800                # 8% of equity per entry
COOLDOWN_BARS = 3
MAX_DRAWDOWN_BPS = 1200        # 12% peak-to-current drawdown halts entries
MAX_SLIPPAGE_BPS = 100
BPS = 10000


class Ema:
    """One EMA: mean of its first span of closes, then 2/(span+1) steps."""

    def __init__(self, span):
        self.span = span
        self.warm = []
        self.value = None

    def step(self, close):
        if self.value is not None:
            self.value += (2.0 / (self.span + 1)) * (close - self.value)
            return
        self.warm.append(close)
        if len(self.warm) == self.span:
            self.value = sum(self.warm) / self.span


class Series:
    """Per-symbol indicator state."""

    def __init__(self):
        self.fast = Ema(FAST_SPAN)
        self.slow = Ema(SLOW_SPAN)
        self.closes = []
        self.gap = None      # fast - slow after the previous bar
        self.now = None      # fast - slow after this bar
        self.down = False    # sell signal held while slow stays above fast


SERIES = {}
COOLDOWN_UNTIL = {}          # symbol -> last seq at which re-entry is allowed
PEAK_EQUITY = [0]            # running peak equity (quote units, int)


def push(bar):
    s = SERIES.get(bar["symbol"])
    if s is None:
        s = Series()
        SERIES[bar["symbol"]] = s
    close = float(int(bar["c"]))
    s.fast.step(close)
    s.slow.step(close)
    s.closes.append(close)
    if len(s.closes) > MOMENTUM_BARS + 1:
        s.closes.pop(0)
    s.gap = s.now
    if s.fast.value is not None and s.slow.value is not None:
        s.now = s.fast.value - s.slow.value
    else:
        s.now = None
    if s.now is None or s.now >= 0:
        s.down = False
    return s


def momentum_ok(s):
    """6-hour return above +1.5%."""
    if len(s.closes) < MOMENTUM_BARS + 1:
        return False
    old = s.closes[0]
    new = s.closes[-1]
    return (new - old) * BPS > old * MOMENTUM_MIN_BPS


def gap_ok(s):
    """Fast-slow gap above 0.3% of the slow EMA."""
    if s.now is None or s.slow.value is None:
        return False
    return s.now * BPS > abs(s.slow.value) * GAP_MIN_BPS


def exits(state, symbol, held, signal):
    if signal:
        return True
    value = state.value(symbol, held.qty)
    cost = held.cost
    if cost <= 0:
        return True
    if value * TAKE_PROFIT_DEN >= cost * TAKE_PROFIT_NUM:
        return True
    return value * STOP_LOSS_DEN <= cost * STOP_LOSS_NUM


def on_batch(state, batch):
    cross_up = set()
    fresh = set()
    for bar in batch["bars"]:
        s = push(bar)
        fresh.add(bar["symbol"])
        if s.gap is None or s.now is None or bar.get("v") == "0":
            continue
        if (s.now > 0 and s.gap is not None and s.now > s.gap
                and momentum_ok(s) and gap_ok(s)):
            # Level entry (not cross-only): a cross is rare in a one-way
            # window, and the guardrail needs >= 8 trades. The momentum,
            # gap and gap-widening filters keep it trend-following; the
            # cooldown and the cross-down exit prevent re-entering a dead
            # trend.
            cross_up.add(bar["symbol"])
        if s.now < 0 and s.gap >= 0:
            s.down = True

    # Track the running equity peak for the drawdown guard.
    if state.equity > PEAK_EQUITY[0]:
        PEAK_EQUITY[0] = state.equity
    drawdown_halt = (
        PEAK_EQUITY[0] > 0
        and (PEAK_EQUITY[0] - state.equity) * BPS > PEAK_EQUITY[0] * MAX_DRAWDOWN_BPS
    )

    if state.warming_up:
        return []

    caps = state.hello["caps"]
    fees = state.hello["fees"]
    # Protocol amounts arrive as decimal strings; normalise to int.
    min_notional = int(fees["min_notional_quote_units"])
    seq = state.seq

    sells = []
    entries = []
    for sym in state.hello["symbols"]:
        symbol = sym["symbol"]
        if symbol not in fresh:
            continue
        held = state.positions.get(symbol)
        if held is not None:
            if exits(state, symbol, held, SERIES[symbol].down):
                sells.append(
                    {
                        "side": "sell",
                        "symbol": symbol,
                        "qty": held.qty,
                        "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    }
                )
                COOLDOWN_UNTIL[symbol] = seq + COOLDOWN_BARS
        elif symbol in cross_up and not drawdown_halt:
            if COOLDOWN_UNTIL.get(symbol, -1) <= seq:
                entries.append(symbol)

    orders = sells[: caps["max_orders_per_bar"]]
    slots = min(len(state.hello["symbols"]), caps["max_open_positions"])
    stake = (state.equity * STAKE_BPS) // BPS
    by_weight = (caps["max_weight_bps"] * state.equity) // BPS
    room = slots - len(state.positions)
    cash = state.cash
    for symbol in entries:
        if room <= 0 or len(orders) >= caps["max_orders_per_bar"]:
            break
        amount = stake if stake < by_weight else by_weight
        if cash < amount:
            amount = cash
        if amount <= 0 or amount < min_notional:
            break
        orders.append(
            {
                "side": "buy",
                "symbol": symbol,
                "notional_quote_units": amount,
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            }
        )
        cash -= amount
        room -= 1
    return orders


run(on_batch)
