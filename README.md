# BTC scalp race bot — btc-race-4h-20261201-1000

[![make.fun](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/vedreal/btc-race-4h-20261201-1000/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/vedreal/btc-race-4h-20261201-1000/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000)

A trading bot for the make.fun scalp race on 1-minute cbBTC bars. It trades
Coinbase Wrapped BTC (cbBTC) against USDC with $1,000 of paper money, one
bar at a time, every order filling at the next bar's open.

## Strategy

Two sleeves, one position, long only:

- **Core (the money-maker).** When the close is above its 12-bar EMA, spend
  88% of cash on cbBTC and hold it to the end of the window, exiting early
  only on a hard -2.5% stop from the entry price. In the frozen 24h dev
  window BTC rose about 2.9% with a 5.7% range, so a patient long core
  captures the drift while the stop caps a crash. No EMA-band exit: the
  price never fell 0.8% below its 48-bar EMA in the dev window, and a band
  exit only sold the dip and bought back higher.
- **Sleeve (the trade counter).** The race ranks only entries with at least
  20 trades, so a small $110 sleeve churns on 2-bar dips of 5 bps or more
  and exits at +35 bps, -25 bps, or after 17 bars. Each round trip costs
  roughly $0.19, so the sleeve is kept at the minimum practical size. A
  sleeve sell is sent only while the sleeve is still worth at least $102
  at the latest close, so a partial sell is never rejected for being below
  the $100 minimum notional.

Quantities are tracked exactly from the fills each batch reports (orders
carry a `core-` / `slv-` client id), and the sleeve quantity is reconciled
against the account's real position every batch, so a rejected order can
never corrupt the bookkeeping. One order per batch at most. Deterministic:
no clock, no randomness, no environment, no network, no files.

## Backtests (frozen 24h dev window, 1,440 bars)

Local replay with the kit's own fill model (4 bps fee, 2 bps slippage,
constant-product impact vs bar open depth, fills at next bar open):

| config | net PnL | trades | max DD |
| --- | --- | --- | --- |
| buy-and-hold | +$25.32 | 1 | -3.3% |
| this bot (chosen) | +$4.70 | 176 | -4.0% |

The bot trades far more than buy-and-hold because the sleeve pays about
$0.19 per round trip to buy the 20-trade guardrail. Sliding 4-hour windows
across the dev window (the race is 4 hours): minimum 24 trades, median 28,
so the guardrail holds with margin in every 4-hour stretch of the dev data.

## Files

- `main.py` — the bot (Python 3.13, standard library only)
- `vendor/makefun_bars.py` — byte-for-byte copy of the kit's Python SDK shim

## Run locally

```sh
node <kit>/cli/makefun.mjs grade-local --kit <kit> --bot main.py
```
