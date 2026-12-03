"""Stocks race bot: momentum-breakout + dip-buying mean reversion.

Strategy (designed from the dev window's own behaviour, no copied code):
- The four xStocks barely move on 1-minute bars (1-9 bps of noise) but do make
  multi-hour legs of 100-350 bps (NVDAX/TSLAX especially). A round trip costs
  ~42 bps, so the bot only trades when a move already in progress is big
  enough to pay for itself.
- Two entry signals per asset, both long-only:
  1. Momentum breakout: the close is up more than 120 bps over the last
     120 minutes. Ride the leg until the 120-minute return turns negative,
     a 200 bps trailing drawdown from the position peak, or 600 bars pass.
  2. Dip buy: the close sits more than 60 bps below its 60-minute EMA after
     a pullback. Sell when the price recovers to the EMA, on a 150 bps stop,
     or after 180 bars.
- Both kinds scale out half the position at +100 bps (momentum) / +40 bps
  (dip) of gain, so winners bank something even if the leg fades.
- Size: 40% of equity per entry (under the 50% per-position cap), at most
  one position per asset. No orders during warm-up, no clock, no network,
  no randomness: fully deterministic from the bar stream alone.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

# --- strategy constants (basis points unless noted) ---
MOM_WIN = 120          # momentum lookback, bars
MOM_THR_BPS = 120      # 120-minute return that counts as a breakout
MOM_TRAIL_BPS = 200    # trailing drawdown from peak that exits a momentum trade
MOM_PARTIAL_BPS = 100  # gain at which half a momentum position is banked
MOM_MAX_HOLD = 600     # bars
MR_EMA_N = 60          # dip reference: 60-minute EMA of closes
MR_DIP_BPS = 60        # close below EMA that counts as a dip
MR_TP_BPS = 40         # gain at which half a dip position is banked
MR_STOP_BPS = 150      # stop loss from entry, bps
MR_MAX_HOLD = 180      # bars
SIZE_FRAC_BPS = 4000   # 40% of equity per entry
MAX_SLIPPAGE_BPS = 150
BPS = 10_000


class AssetState:
    """Per-symbol history and open-trade bookkeeping."""

    def __init__(self):
        self.closes = []        # closes in bar order (ints, raw price units)
        self.ema = None         # 60-bar EMA of closes (float)
        self.entry_price = None  # fill price of the open trade, raw units
        self.peak = None        # highest close since entry, raw units
        self.held = 0           # bars held since the fill
        self.kind = None        # "mom" or "mr"
        self.banked = False     # partial exit already taken

    def note_close(self, close):
        self.closes.append(close)
        if self.ema is None:
            self.ema = float(close)
        else:
            k = 2.0 / (MR_EMA_N + 1)
            self.ema = close * k + self.ema * (1.0 - k)
        if self.entry_price is not None:
            if close > self.peak:
                self.peak = close
            self.held += 1

    def ret_bps(self, win):
        """Return over the last `win` bars, in bps, or None without history."""
        n = len(self.closes)
        if n <= win:
            return None
        return (self.closes[-1] * BPS) // self.closes[-1 - win] - BPS

    def dip_bps(self):
        """How far the latest close sits below the EMA, in bps, or None."""
        if self.ema is None or not self.closes:
            return None
        return int(self.ema * BPS // self.closes[-1]) - BPS


class Bot:
    def __init__(self, state):
        self.state = state
        self.assets = {s: AssetState() for s in state.symbols}

    def on_hello(self, state):
        pass

    def on_batch(self, state, batch):
        # 1. Record fills first: a buy fill sets the trade's entry price.
        for fill in batch.get("fills", []):
            if fill.get("status") != "filled":
                continue
            sym = fill["symbol"]
            ast = self.assets.get(sym)
            if ast is None:
                continue
            if fill["side"] == "buy":
                ast.entry_price = int(fill["price"])
                ast.peak = int(fill["price"])
                ast.held = 0
                ast.banked = False
                # kind was set when the order was decided; keep it.
            # A sell that empties the position clears the trade record.
            if fill["side"] == "sell" and sym not in state.positions:
                ast.entry_price = None
                ast.peak = None
                ast.held = 0
                ast.kind = None
                ast.banked = False

        # 2. Record this batch's closes. A minute in which the recorder
        # took no sample of an asset has no bar for it, so track which
        # assets actually sent one: state.close() would otherwise hand
        # back a stale close from an earlier minute.
        present = set()
        for bar in batch["bars"]:
            ast = self.assets.get(bar["symbol"])
            if ast is not None:
                ast.note_close(int(bar["c"]))
                present.add(bar["symbol"])

        if state.warming_up:
            return []

        orders = []
        cash_left = state.cash
        for sym in state.symbols:
            ast = self.assets[sym]
            held = state.positions.get(sym)
            if sym not in present:
                # No bar for this asset this minute: its latest close is
                # stale, so neither enter nor exit on it. Per-asset state
                # (closes, EMA, held bars) is untouched until its next bar.
                continue
            price = state.close(sym)
            if price is None:
                continue
            if held is not None:
                order = self._exit_order(state, sym, ast, held, price)
                if order is not None:
                    orders.append(order)
            else:
                # A position whose fill has not arrived yet still counts as open.
                if ast.entry_price is not None:
                    continue
                order = self._entry_order(state, sym, ast, price, cash_left)
                if order is not None:
                    orders.append(order)
                    cash_left -= order["notional_quote_units"]
        return orders

    def _exit_order(self, state, sym, ast, held, price):
        if ast.entry_price is None:
            # Position opened before we saw its fill (should not happen);
            # use cost basis from the account as the entry price.
            ast.entry_price = held.cost
            ast.peak = price
            ast.held = 0
            ast.kind = "mom"
            ast.banked = False
        gain_bps = (price * BPS) // ast.entry_price - BPS
        trail_bps = (ast.peak * BPS) // price - BPS
        qty = held.qty
        sell_qty = 0
        if ast.kind == "mom":
            ret = ast.ret_bps(MOM_WIN)
            if not ast.banked and gain_bps >= MOM_PARTIAL_BPS:
                sell_qty = qty // 2
                ast.banked = True
            elif (ret is not None and ret < 0) or trail_bps >= MOM_TRAIL_BPS \
                    or ast.held >= MOM_MAX_HOLD:
                sell_qty = qty
        else:  # dip trade
            recovered = ast.ema is not None and price >= ast.ema
            stop = (ast.entry_price * BPS) // price - BPS >= MR_STOP_BPS
            if not ast.banked and gain_bps >= MR_TP_BPS:
                sell_qty = qty // 2
                ast.banked = True
            elif recovered or gain_bps >= MR_TP_BPS or stop \
                    or ast.held >= MR_MAX_HOLD:
                sell_qty = qty
        if sell_qty <= 0:
            return None
        # A partial sell must still be worth >= 1 USDC; a full sell empties.
        if sell_qty < qty and state.value(sym, sell_qty, price) < 1_000_000:
            return None
        return {"side": "sell", "symbol": sym, "qty": sell_qty,
                "max_slippage_bps": MAX_SLIPPAGE_BPS}

    def _entry_order(self, state, sym, ast, price, cash_left):
        kind = None
        ret = ast.ret_bps(MOM_WIN)
        if ret is not None and ret > MOM_THR_BPS:
            kind = "mom"
        else:
            dip = ast.dip_bps()
            if dip is not None and dip > MR_DIP_BPS:
                kind = "mr"
        if kind is None:
            return None
        spend = state.equity * SIZE_FRAC_BPS // BPS
        spend = min(spend, state.weight_room(sym), cash_left)
        if spend < 1_000_000:
            return None
        ast.kind = kind
        return {"side": "buy", "symbol": sym,
                "notional_quote_units": spend,
                "max_slippage_bps": MAX_SLIPPAGE_BPS}


def main():
    bot = None

    def on_hello(state):
        nonlocal bot
        bot = Bot(state)

    def on_batch(state, batch):
        return bot.on_batch(state, batch)

    makefun_bars.run(on_batch, on_hello=on_hello)


if __name__ == "__main__":
    main()
