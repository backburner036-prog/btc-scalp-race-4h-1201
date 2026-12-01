"""BTC scalp race bot: a three-tier EMA(11) slice grid on cbBTC/USDC 1-minute bars.

The idea (found by sweeping the published dev window offline with a simulator
that replicates the harness fill math exactly, including one detail that
matters a lot: every fill of a symbol at one open walks the SAME pool along
its curve, in reply order, so a burst of $100 orders pays rising impact on
each later slice instead of the fresh-pool impact of the first). One-minute
cbBTC closes mean-revert around a slow EMA, but a full round trip costs
~15 bps (4 bps fee + 2 bps slippage + ~1.4 bps of pool impact per leg at
$100, more inside a burst), so a trade only pays when it catches a move
wider than that. The bot therefore works in three tiers that share one cash
pool and one $100 slice size, one buy burst per bar, and one sell order per
tier per bar:

  - Tight tier (the trade-count engine): buys $100 slices on shallow dips
    (close >= 5 bps below EMA(11)) and sells them on solid rips (close >= 20
    bps above it). A 5/20 cycle clears the ~15 bps round-trip cost, and the
    shallow buy band fires often enough that every 240-bar block clears 20
    trades, even the quiet ones.
  - Wide tier (the profit engine): bought on the same shallow dips, but sold
    only on big rips (close >= 28 bps above the EMA). Wide slices hold longer
    and bank the extra 8 bps of reversion the tight tier leaves on the table;
    selling them one at a time keeps the walked-pool impact small.
  - Core tier (the drift engine): a few slices bought only on deep dips
    (close >= 12 bps below the EMA) and sold on big rips (close >= 22 bps
    above it). They hold far longer and ride the window's drift.

One buy burst per bar (up to 4 slices), allocated core first on deep dips,
then wide, then tight; on shallow dips wide first, then tight. Sells are
independent per tier, so one bar can sell a wide slice and a tight slice at
once. Each sell is a single order for one slice's quantity at the close,
identical across tiers (the harness rejects any order the position cannot
cover); the bot never sends a remainder-sized order, because selling the
leftover stub at a rip was measured to cost ~$2 on the dev window versus
letting it ride to the next rip or the final flatten. The total position is
capped at 10 slices ($1,000) so the bot never enters a quiet stretch fully
invested with no cash to buy its dips.

Rules, decided on each bar's close and filled at the next bar's open:
  - EMA(11) of closes, seeded as the mean of the first 11 closes.
  - First entry: once the EMA is seeded, buy a burst (wide first, then
    tight) the first time a close lands at or below the EMA.
  - One order per $100 slice, max slippage 100 bps, never more than the cash
    on hand, never more than the position cap. No network, no wall clock, no
    randomness: the same bars always give the same orders.

Protocol: agent-fun/bars-replay/v1, spoken through the kit's Python shim
(vendor/makefun_bars.py, a byte-identical copy of sdk/makefun_bars.py).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"

EMA_SPAN = 11
TIGHT_BUY_BPS = 5
TIGHT_SELL_BPS = 20
TIGHT_CAP = 5
WIDE_BUY_BPS = 5
WIDE_SELL_BPS = 28
WIDE_CAP = 3
CORE_BUY_BPS = 12
CORE_SELL_BPS = 22
CORE_CAP = 2
TOTAL_CAP = 10
BURST_BUY = 4
BURST_SELL = 1
SLICE_QUOTE_UNITS = 100_000_000  # $100, the minimum buy notional
MAX_SLIPPAGE_BPS = 100


class ThreeTierGrid:
    """The strategy state: one EMA plus the virtual slice counts per tier."""

    def __init__(self):
        self.warm = []
        self.ema = None
        self.started = False
        self.tight = 0
        self.wide = 0
        self.core = 0

    def _step_ema(self, close):
        """Step EMA(11) with a new close (raw price units, float)."""
        if self.ema is not None:
            self.ema += (2.0 / (EMA_SPAN + 1)) * (close - self.ema)
            return True
        self.warm.append(close)
        if len(self.warm) == EMA_SPAN:
            self.ema = sum(self.warm) / EMA_SPAN
            return True
        return False

    def _slice_qty(self, state, close):
        """Quantity of the symbol worth SLICE_QUOTE_UNITS at `close`.

        Rounded up, so one slice is worth at least $100 at the latest close
        and clears the minimum notional.
        """
        info = state.symbols[SYMBOL]
        quote_scale = state.hello["capital"]["quote_scale"]
        numerator = SLICE_QUOTE_UNITS * 10 ** (info["qty_scale"] + info["price_scale"])
        denominator = close * 10 ** quote_scale
        return -(-numerator // denominator)

    def _buy_order(self):
        """One $100 buy order."""
        return {"side": "buy", "symbol": SYMBOL,
                "notional_quote_units": SLICE_QUOTE_UNITS,
                "max_slippage_bps": MAX_SLIPPAGE_BPS}

    def _sell_order(self, state, close):
        """One sell order for a single slice at `close`.

        The quantity is one slice's worth at the latest close, capped at the
        quantity held. Every tier computes it from the same held quantity,
        so simultaneous tier sells are identical orders and the harness
        rejects any the position cannot cover.
        """
        held = state.positions.get(SYMBOL)
        if held is None or held.qty <= 0:
            return None
        qty = self._slice_qty(state, close)
        if qty > held.qty:
            qty = held.qty
        return {"side": "sell", "symbol": SYMBOL, "qty": qty,
                "max_slippage_bps": MAX_SLIPPAGE_BPS}

    def on_batch(self, state, batch):
        for bar in batch["bars"]:
            if bar["symbol"] == SYMBOL:
                self._step_ema(float(int(bar["c"])))
        if state.warming_up or self.ema is None:
            return []
        close = state.close(SYMBOL)
        if close is None:
            return []
        ema = self.ema
        dev_bps = (close - ema) * 10000.0 / ema
        held = state.positions.get(SYMBOL)
        held_qty = held.qty if held is not None else 0
        total = self.tight + self.wide + self.core
        room = TOTAL_CAP - total
        orders = []

        # One buy burst per bar, allocated core first on deep dips, then
        # wide, then tight; on shallow dips wide first, then tight.
        if dev_bps <= -TIGHT_BUY_BPS and room > 0:
            nbuy = min(BURST_BUY, room, state.cash // SLICE_QUOTE_UNITS)
            ncore = 0
            if dev_bps <= -CORE_BUY_BPS:
                ncore = min(nbuy, CORE_CAP - self.core)
            nwide = min(nbuy - ncore, WIDE_CAP - self.wide)
            ntight = min(nbuy - ncore - nwide, TIGHT_CAP - self.tight)
            self.core += ncore
            self.wide += nwide
            self.tight += ntight
            orders += [self._buy_order() for _ in range(ncore + nwide + ntight)]
            if ncore + nwide + ntight > 0:
                self.started = True

        # First entry: a burst (wide first, then tight) the first time a
        # close lands at or below the EMA, once the EMA is seeded.
        if not self.started and dev_bps <= 0.0 and room > 0:
            nbuy = min(BURST_BUY, room, state.cash // SLICE_QUOTE_UNITS)
            nwide = min(nbuy, WIDE_CAP - self.wide)
            ntight = min(nbuy - nwide, TIGHT_CAP - self.tight)
            self.wide += nwide
            self.tight += ntight
            orders += [self._buy_order() for _ in range(nwide + ntight)]
            if nwide + ntight > 0:
                self.started = True

        # Sells are independent per tier: one bar can sell a wide slice and
        # a tight slice at once. Each tier sells at most BURST_SELL slices.
        if dev_bps >= WIDE_SELL_BPS and self.wide > 0 and held_qty > 0:
            count = min(BURST_SELL, self.wide)
            self.wide -= count
            for _ in range(count):
                order = self._sell_order(state, close)
                if order is not None:
                    orders.append(order)
        if dev_bps >= TIGHT_SELL_BPS and self.tight > 0 and held_qty > 0:
            count = min(BURST_SELL, self.tight)
            self.tight -= count
            for _ in range(count):
                order = self._sell_order(state, close)
                if order is not None:
                    orders.append(order)
        if dev_bps >= CORE_SELL_BPS and self.core > 0 and held_qty > 0:
            count = min(BURST_SELL, self.core)
            self.core -= count
            for _ in range(count):
                order = self._sell_order(state, close)
                if order is not None:
                    orders.append(order)
        return orders


def main():
    bot = ThreeTierGrid()
    makefun_bars.run(bot.on_batch)


if __name__ == "__main__":
    main()
