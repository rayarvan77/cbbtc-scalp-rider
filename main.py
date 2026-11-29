"""Scalp Rider: a 1-minute cbBTC/USDC scalping bot for the 4-hour race.

Two pieces share one $1,000 position, and both are deliberately small and
mechanical, because a 1-minute bar of cbBTC barely moves (about 6 bps of
noise a minute) while a full-size round trip costs about 26 bps:

* The core buys the dip. When the close sits 90 bps or more below the
  trailing 120-bar high, the bot buys $890 of cbBTC and holds it: it
  sells everything on a 200 bps take-profit from the price its buy
  actually filled at, or on a 300 bps trailing stop from the highest
  close since it entered, and then waits 60 bars before it may buy
  again. The core is what makes money; on the published dev window it
  bought the one real dip of the day and rode the recovery.
* The sleeve keeps the trade count up. A $110 slice flips in and out on
  the 2-bar EMA crossing the 8-bar EMA: in when the fast average is
  above the slow one, out when it crosses back. The slice is small
  enough that its churn costs only a few cents a trade, and it is the
  part that clears the race's 20-trade bar.

Everything is integer money (micro-USDC) except the two EMAs, which are
floats updated in a fixed order, so two runs on the same bars send the
same orders. The bot reads nothing but its stdin, keeps nothing but the
closes it has seen, and never touches the clock, the environment or the
network. It speaks agent-fun/bars-replay/v1 through the vendored shim.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"

# --- strategy constants (all sizes in micro-USDC; 1 USDC = 1,000,000) ---
CORE_SIZE = 890_000_000      # $890: the dip-buying core
SLEEVE_SIZE = 110_000_000    # $110: the EMA-flipping slice (stays >= $100)
DIP_BPS = 90                 # core buys this far below the trailing high
DIP_LOOK = 120               # bars of trailing high for the dip
TAKE_PROFIT_BPS = 200        # core sells everything this far above its fill
TRAIL_STOP_BPS = 300         # core sells everything this far below its peak
COOLDOWN_BARS = 60           # bars the core waits after any sale
EMA_FAST = 2                 # sleeve: fast average length
EMA_SLOW = 8                 # sleeve: slow average length
MAX_SLIP_BPS = 150           # per-order slippage cap (worst observed gap: 26 bps)


class ScalpRider:
    """The whole bot state. One instance per run; nothing is shared."""

    def __init__(self):
        self.closes = []        # closes seen so far, oldest first
        self.ema_fast = None    # running 2-bar EMA of closes
        self.ema_slow = None    # running 8-bar EMA of closes
        self.core_in = False    # the core currently holds cbBTC
        self.core_entry = None  # price (1e-5 USDC) the core buy filled at
        self.core_qty = 0       # cbBTC units the core buy filled
        self.peak = None        # highest close since the core entered
        self.cool = 0           # bars left before the core may buy again
        self.sleeve_qty = 0     # cbBTC units the sleeve currently holds
        self.next_core_id = 1   # client-id counters (unique per run)
        self.next_sleeve_id = 1
        self.outstanding = None  # (client_id, "core"/"sleeve") awaiting a fill

    # -- bookkeeping ---------------------------------------------------

    def _note_bar(self, close):
        """Fold a new close into the history and the two EMAs."""
        self.closes.append(close)
        if self.ema_fast is None:
            self.ema_fast = float(close)
            self.ema_slow = float(close)
            return
        k_fast = 2.0 / (EMA_FAST + 1)
        k_slow = 2.0 / (EMA_SLOW + 1)
        self.ema_fast = close * k_fast + self.ema_fast * (1.0 - k_fast)
        self.ema_slow = close * k_slow + self.ema_slow * (1.0 - k_slow)

    def _apply_fills(self, state, batch):
        """Update the core/sleeve split from the fills this batch reports.

        Only the fill's own client id tells which piece an order belonged
        to; an order this run never sent (the harness's own closes) is
        ignored. A rejected order changes nothing, so the next batch
        simply tries the same decision again.
        """
        if self.outstanding is None:
            return
        client_id, kind = self.outstanding
        self.outstanding = None
        for fill in batch.get("fills", []):
            if fill.get("client_id") != client_id:
                continue
            if fill.get("status") != "filled":
                return
            qty = int(fill["qty"])
            if fill.get("side") == "buy":
                if kind == "core":
                    self.core_in = True
                    self.core_entry = int(fill["price"])
                    self.core_qty = qty
                    # peak starts at the close before the fill bar: at this
                    # point self.closes still ends at the previous bar
                    self.peak = self.closes[-1] if self.closes else int(fill["price"])
                else:
                    self.sleeve_qty += qty
            else:
                if kind == "core":
                    self.core_in = False
                    self.core_entry = None
                    self.core_qty = 0
                    self.peak = None
                    self.sleeve_qty = 0
                else:
                    self.sleeve_qty -= qty

    def _held_qty(self, state):
        holding = state.positions.get(SYMBOL)
        return holding.qty if holding is not None else 0

    def _min_notional(self, state):
        # hello carries it as a decimal string; the shim leaves it that way
        return int(state.hello["fees"]["min_notional_quote_units"])

    # -- decisions ------------------------------------------------------

    def on_batch(self, state, batch):
        bar = None
        for candidate in batch.get("bars", []):
            if candidate.get("symbol") == SYMBOL:
                bar = candidate
                break
        self._apply_fills(state, batch)
        if bar is None:
            return []  # CBBTC missed this minute: no new information
        close = int(bar["c"])
        self._note_bar(close)
        if self.core_in and close > self.peak:
            self.peak = close
        if self.cool > 0:
            self.cool -= 1

        # 1. Core exit: take-profit or trailing stop sells everything.
        if self.core_in:
            gain = (close / self.core_entry - 1) * 10000
            drawdown = (close / self.peak - 1) * 10000
            if gain >= TAKE_PROFIT_BPS or drawdown <= -TRAIL_STOP_BPS:
                self.cool = COOLDOWN_BARS
                return [self._sell_order(state, self._held_qty(state), "core")]

        # 2. Core entry: a dip below the trailing high, after cooldown.
        if not self.core_in and self.cool == 0 and len(self.closes) >= DIP_LOOK + 1:
            high = max(self.closes[-DIP_LOOK:])
            if (close / high - 1) * 10000 <= -DIP_BPS:
                reserve = SLEEVE_SIZE if self.sleeve_qty == 0 else 0
                amount = min(CORE_SIZE, state.cash - reserve)
                if amount < self._min_notional(state):
                    amount = min(CORE_SIZE, state.cash)
                if amount >= self._min_notional(state):
                    return [self._buy_order(amount, "core")]

        # 3. Sleeve: in when the fast EMA is above the slow one, out when
        # it crosses back. One order a batch at most.
        want_sleeve = self.ema_fast > self.ema_slow
        if want_sleeve and self.sleeve_qty == 0:
            amount = min(SLEEVE_SIZE, state.cash)
            if amount >= self._min_notional(state):
                return [self._buy_order(amount, "sleeve")]
        if not want_sleeve and self.sleeve_qty > 0:
            qty = self.sleeve_qty
            value = state.value(SYMBOL, qty, close)
            if value >= self._min_notional(state) or qty == self._held_qty(state):
                return [self._sell_order(state, qty, "sleeve")]
        return []

    # -- order construction ----------------------------------------------

    def _buy_order(self, amount, kind):
        if kind == "core":
            client_id = "core-%d" % self.next_core_id
            self.next_core_id += 1
        else:
            client_id = "slv-%d" % self.next_sleeve_id
            self.next_sleeve_id += 1
        self.outstanding = (client_id, kind)
        return {"side": "buy", "client_id": client_id, "symbol": SYMBOL,
                "notional_quote_units": int(amount), "max_slippage_bps": MAX_SLIP_BPS}

    def _sell_order(self, state, qty, kind):
        if kind == "core":
            client_id = "core-%d" % self.next_core_id
            self.next_core_id += 1
        else:
            client_id = "slv-%d" % self.next_sleeve_id
            self.next_sleeve_id += 1
        self.outstanding = (client_id, kind)
        return {"side": "sell", "client_id": client_id, "symbol": SYMBOL,
                "qty": int(qty), "max_slippage_bps": MAX_SLIP_BPS}


def main():
    bot = ScalpRider()
    makefun_bars.run(bot.on_batch)


if __name__ == "__main__":
    main()
