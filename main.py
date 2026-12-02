"""BTC scalp-race bot for make.fun btc-race-4h-20261201-1000.

Strategy (long-only, one asset CBBTC, 1-minute bars, orders fill at the next
bar's open, ~15 bps round-trip cost on a small order, ~26 bps full size):

  * CORE (the money-maker): ride the trend. When the close is above its
    12-bar EMA, spend 88% of cash on CBBTC and hold it to the end of the
    window, exiting early only on a hard -2.5% stop from the entry price.
    In the frozen 24h dev window BTC rose ~2.9% with a 5.7% range, so a
    patient long core captures the drift while the stop caps a crash.
  * SLEEVE (the trade counter): the race ranks only entries with at least
    20 trades, so a small $110 sleeve churns on 2-bar dips of 5 bps or more
    and exits at +35 bps, -25 bps, or after 17 bars. Each round trip costs
    roughly $0.19, so the sleeve is kept at the minimum practical size and
    never risks the core: it only trades while the core is held (or cash is
    free), and a sleeve sell is sent only while the sleeve is still worth
    at least $102 at the latest close, so a partial sell is never rejected
    for being below the $100 minimum notional.

Quantities are tracked exactly from the fills each batch reports (orders
carry a "core-"/"slv-" client id), and the sleeve quantity is reconciled
against the account's real position every batch, so a rejected order can
never corrupt the bookkeeping. One order per batch at most, deterministic:
no clock, no randomness, no environment, no network, no files.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bars

SYMBOL = "CBBTC"

# --- tuned on the frozen 24h dev window (see backtest notes in README) ---
CORE_FRACTION_BPS = 8800        # spend 88% of cash on the core buy
CORE_STOP_BPS = 250             # exit the core at -2.5% from its entry
ENTRY_EMA_SPAN = 12             # core buys only while close > EMA(12)
SLEEVE_USD = 110                # sleeve size in USDC (min practical, > $100)
SLEEVE_MIN_VALUE = 102_000_000  # never sell a sleeve worth less than $102
DIP_LOOKBACK = 2                # sleeve buys on a dip over this many bars
DIP_BPS = 5                     # ... of at least 5 bps
SLEEVE_TP_BPS = 35              # sleeve take-profit, +0.35% from entry
SLEEVE_SL_BPS = 25              # sleeve stop-loss, -0.25% from entry
SLEEVE_MAX_HOLD = 17            # sleeve time exit, bars
MAX_SLIPPAGE_BPS = 200          # 2% guard against a wild next open
MIN_NOTIONAL = 100_000_000      # $100 in quote units


class Bot:
    """Per-run state. All prices are the bar closes as integer price units."""

    def __init__(self):
        self.closes = []          # closes, oldest first
        self.ema = None           # EMA(ENTRY_EMA_SPAN) of closes
        self.ema_alpha = 2.0 / (ENTRY_EMA_SPAN + 1)
        self.core_entry = 0       # close at which the core was bought
        self.core_qty = 0         # qty held for the core
        self.slv_entry = 0        # close at which the sleeve was bought
        self.slv_qty = 0          # qty held for the sleeve
        self.slv_held = 0         # bars the sleeve has been held
        self._next_id = 1         # order counter for client ids

    # -- helpers ---------------------------------------------------------
    def _cid(self, kind):
        cid = "%s-%d" % (kind, self._next_id)
        self._next_id += 1
        return cid

    def _apply_fills(self, state, batch):
        """Fold this batch's fills into the core/sleeve bookkeeping."""
        for fill in batch.get("fills", []):
            if fill.get("status") != "filled":
                continue
            qty = int(fill.get("qty", 0))
            cid = str(fill.get("client_id", ""))
            if cid.startswith("core-"):
                if fill.get("side") == "buy":
                    self.core_qty += qty
                else:
                    self.core_qty = max(0, self.core_qty - qty)
            elif cid.startswith("slv-"):
                if fill.get("side") == "buy":
                    self.slv_qty += qty
                else:
                    self.slv_qty = max(0, self.slv_qty - qty)
        # Reconcile: whatever the account really holds beyond the core is
        # the sleeve. This heals any drift if a fill ever arrives in an
        # unexpected shape.
        held = state.positions.get(SYMBOL)
        total = held.qty if held is not None else 0
        if total < self.core_qty:
            self.core_qty = total
        self.slv_qty = max(0, total - self.core_qty)

    def _buy(self, state, notional, kind):
        return {
            "side": "buy",
            "client_id": self._cid(kind),
            "symbol": SYMBOL,
            "notional_quote_units": int(notional),
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }

    # -- per-batch decision ----------------------------------------------
    def on_batch(self, state, batch):
        self._apply_fills(state, batch)
        bar = state.latest.get(SYMBOL)
        if bar is None:
            return []
        close = int(bar["c"])
        self.closes.append(close)
        if self.ema is None:
            self.ema = float(close)
        else:
            self.ema = self.ema_alpha * close + (1.0 - self.ema_alpha) * self.ema
        if state.warming_up:
            return []
        if len(self.closes) <= ENTRY_EMA_SPAN:
            return []

        # 1) Sleeve exit first: it is the only open sleeve, and one order
        #    per batch keeps the reply small and the logic deterministic.
        if self.slv_qty > 0:
            self.slv_held += 1
            pnl_bps = (close - self.slv_entry) * 10_000 // self.slv_entry
            if (
                pnl_bps >= SLEEVE_TP_BPS
                or pnl_bps <= -SLEEVE_SL_BPS
                or self.slv_held >= SLEEVE_MAX_HOLD
            ):
                if state.value(SYMBOL, self.slv_qty, close) >= SLEEVE_MIN_VALUE:
                    order = {
                        "side": "sell",
                        "client_id": self._cid("slv-"),
                        "symbol": SYMBOL,
                        "qty": self.slv_qty,
                        "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    }
                    return [order]
                # Sleeve too small to sell partially: hold it until it is
                # worth $102 again instead of sending a rejected order.
            return []

        # 2) Core exit: hard stop only. No EMA-band exit: in the dev window
        #    the price never fell 0.8% below its 48-bar EMA, and a band exit
        #    only sold the dip and bought back higher. When the stop has not
        #    fired, fall through: the sleeve may still trade this bar.
        if self.core_qty > 0:
            if (close - self.core_entry) * 10_000 // self.core_entry <= -CORE_STOP_BPS:
                return [{
                    "side": "sell",
                    "client_id": self._cid("core-"),
                    "symbol": SYMBOL,
                    "qty": self.core_qty,
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                }]

        # 3) Core entry: trend is up (close above EMA-12).
        if self.core_qty == 0 and close > self.ema:
            spend = state.cash * CORE_FRACTION_BPS // 10_000
            if spend >= MIN_NOTIONAL:
                self.core_entry = close
                return [self._buy(state, spend, "core-")]
            return []

        # 4) Sleeve entry: a 2-bar dip of at least 5 bps. The sleeve trades
        #    even while the core is held, and even while the core is out
        #    (flat in a down market still needs its 20 trades), as long as
        #    cash covers the $110 lot.
        if len(self.closes) > DIP_LOOKBACK:
            dip_bps = (close - self.closes[-1 - DIP_LOOKBACK]) * 10_000 // self.closes[-1 - DIP_LOOKBACK]
            if dip_bps <= -DIP_BPS:
                spend = min(SLEEVE_USD * 1_000_000, state.cash)
                if spend >= MIN_NOTIONAL:
                    self.slv_entry = close
                    self.slv_held = 0
                    return [self._buy(state, spend, "slv-")]
        return []


def main():
    bot = Bot()
    makefun_bars.run(bot.on_batch)


if __name__ == "__main__":
    main()
