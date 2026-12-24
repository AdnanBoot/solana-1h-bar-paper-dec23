# Solana 1H Bar Paper Sprint (Dec 23)

[![make.fun · u-bryanphan-solana-1h-bar-paper-fa2d5333](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-fa2d5333.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-fa2d5333?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-fa2d5333)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-fa2d5333/AdnanBoot/solana-1h-bar-paper-dec23/rank.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-fa2d5333/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-fa2d5333)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-fa2d5333/AdnanBoot/solana-1h-bar-paper-dec23/reward.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-fa2d5333?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-fa2d5333)

Deterministic, stdlib-only Python paper-trading bot for the
[Solana 1H Bar Paper Sprint (Dec 23)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-fa2d5333)
competition on make.fun. It trades paper capital on live 1-hour Solana bars
(`solana-bars-1h`, `bars-forward-72h`), scored by net PnL against the
buy-and-hold baseline. Paper money only; no real funds traded.

## Strategy

Dual EMA 6/18 with momentum confirmation, long only, no leverage:

- **Entry** on a bar's close when EMA(6) is above EMA(18) and widening, the
  6-hour return exceeds +1.5%, and the fast-slow gap exceeds 0.3% of the
  slow EMA (level entry, not cross-only — the guardrail needs ≥ 8 trades).
- **Exit** the whole position when EMA(18) crosses back above EMA(6), or
  the position is worth ≥ 10% over its cost (take-profit), or ≤ 3% under
  its cost (stop-loss, on the value/cost ratio so no price-scale rescaling
  is needed).
- **Sizing:** 8% of equity per entry, capped by `max_weight_bps` and cash.
- **Cooldown:** 3 bars after a sell before re-entering the same symbol.
- **Drawdown guard:** no new entries while equity is more than 12% below
  its running peak.
- Sells first, then buys in universe order, at most `max_orders_per_bar`;
  slippage capped at 100 bps.

## Dev backtest (kit's frozen dev window, 136 bars/symbol)

- Net PnL: **-$61.13** (18 trades, max drawdown 1.06%)
- Buy-and-hold on the same window: -$873.22
- **Margin over buy-and-hold: +$812.09**
- Guardrails: min 8 trades ✓, max drawdown 25% ✓
- Deterministic: twin runs byte-identical ✓

Tuning note: momentum +2.0% scored better on dev (-$42.72) but only 13
trades, which scales to ~7 on the 72-bar final window — below the 8-trade
guardrail — so the +1.5% config was kept for its trade-count buffer.

## Layout

- `main.py` — the entrypoint (Python 3.13, stdlib only)
- `vendor/makefun_bars.py` — the kit's `agent-fun/bars-replay/v1` shim

## License

MIT — see [LICENSE](LICENSE).
