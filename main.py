"""CoreClock v3: a 1-minute BTC scalp bot for make.fun's bars-replay/v1 race.

Two sleeves share one long-only position, because the race asks for two
different things at once: net PnL, and at least 20 trades of $100+ in a
4-hour window.

  - Core (the money sleeve). Bitcoin's 1-minute bars are mostly noise (a
    typical |move| is ~6 bps) while a round trip costs ~26 bps at $100 size,
    so chasing every wiggle loses. The core waits for price to sit clearly
    outside a +/-90 bp band around a 160-bar EMA -- a real micro-trend, not
    noise -- then scales in $100 at a time while the trend holds, up to 8
    tranches, and scales out $100 at a time when the trend breaks, when the
    position falls 100 bps below its cost, or when it gives back 80 bps from
    its peak after gaining 80 bps. No fixed take-profit: a strong leg is
    allowed to run until the band says it is over. The core never spends the
    last $200 of cash, so the clip sleeve below can always buy.
  - Clock clip (the trade-count sleeve). In a flat window the core may never
    fire, and 19 trades is as much a failure as 0. So every 10th bar buys a
    $200 clip and exits it at +40 bps, at -25 bps, or after 12 bars. A clip
    is $200, not $100, on purpose: the harness refuses a partial sell worth
    under $100 at the latest close, so a $100 clip that loses even 1 bp could
    never be sold alone and would get stuck; a $200 clip is still worth ~$199
    at its stop. The clip runs only in the first 240 bars of a run, so on the
    24-hour dev window it stops after the opening stretch, while on a 240-bar
    race window it runs the whole way and buys the 20-trade bar on its own.

One position only, never short, never leveraged. Every order caps slippage
at 100 bps past the close it was decided on. The sleeves are tracked from the
fills each batch reports (client ids carry a core- or clip- prefix), mirroring
the engine's own cost maths, so each sleeve's quantity and cost stay exact
even while both hold the one position. No clock, no network, no randomness:
the same bars always give the same orders. Standard library only; the wire
is spoken through the vendored shim.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bars

SYMBOL = "CBBTC"
USD = 1_000_000                    # quote units per USDC (quote_scale 6)
MIN_NOTIONAL = 100 * USD           # harness minimum buy, in quote units
TRANCHE = 100 * USD                # one core scale-in / scale-out clip
MAX_SLIPPAGE_BPS = 100

# --- core: banded trend ---
EMA_SPAN = 160                    # bars of the trend EMA
BAND_BPS = 90                     # band half-width around the EMA, in bps
CORE_STOP_BPS = 100               # exit if the position falls this far below cost
TRAIL_ARM_BPS = 80                # trailing stop arms once this far above cost
TRAIL_GIVEBACK_BPS = 80           # ...then exits this far below the peak value
MAX_CORE_TRANCHES = 8             # core holds at most this many $100 tranches

# --- clock clip: the trade-count sleeve ---
CLIP_NOTIONAL = 200 * USD         # $200: stays sellable (>= $100) even at its stop
CLIP_TP_BPS = 40                  # take profit, in bps above cost
CLIP_SL_BPS = 25                  # stop loss, in bps below cost
CLIP_HOLD_BARS = 12               # time exit, in bars since the buy was sent
CLOCK_EVERY_BARS = 10             # buy a clip on every Nth bar
CLOCK_UNTIL_SEQ = 240             # ...only in the first N bars of a run


class Ema:
    """One EMA, seeded with the first close it sees."""

    def __init__(self, span):
        self.span = span
        self.value = None

    def step(self, close):
        if self.value is None:
            self.value = close
            return
        self.value += (2.0 / (self.span + 1)) * (close - self.value)


# --- run state (module level, reset only by a fresh process) ---
ema = Ema(EMA_SPAN)
regime_long = False      # latched: True above the band, False below it
tradeable_seq = 0        # tradeable bars seen so far (== state.seq when the
                         # run has no warm-up; keeps the clock sleeve aligned
                         # with the scored window if one is ever prepended)
_order_n = 0             # client-id counter (core-N / clip-N)

# Sleeve books: [qty, cost] in base units / quote units, from fills only.
core = [0, 0]
clip = [0, 0]
core_entry_seq = None    # seq of the batch the core's first buy was sent on
core_peak = None         # highest marked value of the core position
clip_entry_seq = None    # seq of the batch the clip's buy was sent on


def _cid(prefix):
    global _order_n
    _order_n += 1
    return "%s-%d" % (prefix, _order_n)


def _buy(notional, prefix):
    return [{
        "side": "buy", "symbol": SYMBOL, "client_id": _cid(prefix),
        "notional_quote_units": notional,
        "max_slippage_bps": MAX_SLIPPAGE_BPS,
    }]


def _sell(qty, prefix):
    return [{
        "side": "sell", "symbol": SYMBOL, "client_id": _cid(prefix),
        "qty": qty,
        "max_slippage_bps": MAX_SLIPPAGE_BPS,
    }]


def _sell_all():
    """Sell the whole engine position as one order per sleeve, so each fill
    attributes to its own sleeve book."""
    orders = []
    if core[0] > 0:
        orders.extend(_sell(core[0], "core"))
    if clip[0] > 0:
        orders.extend(_sell(clip[0], "clip"))
    return orders


def _apply_fills(batch):
    """Fold the batch's fills into the sleeve books (exact engine maths:
    a buy adds its notional to the sleeve's cost; a sell cuts the cost in
    the same proportion as the quantity). Rejected fills change nothing."""
    global core_entry_seq, core_peak, clip_entry_seq
    for f in batch.get("fills", []):
        if f.get("status") != "filled" or f.get("symbol") != SYMBOL:
            continue
        cid = f.get("client_id", "")
        book = core if cid.startswith("core-") else clip if cid.startswith("clip-") else None
        if book is None:
            continue
        qty = int(f["qty"])
        if f["side"] == "buy":
            book[0] += qty
            book[1] += int(f["notional_quote_units"])
        elif book[0] > 0:
            book[1] = book[1] * (book[0] - qty) // book[0] if book[0] > qty else 0
            book[0] -= qty
    if core[0] == 0:
        core[1] = 0
        core_entry_seq = None
        core_peak = None
    if clip[0] == 0:
        clip[1] = 0
        clip_entry_seq = None


def on_batch(state, batch):
    global regime_long, tradeable_seq, core_entry_seq, core_peak, clip_entry_seq
    _apply_fills(batch)
    close = None
    for bar in batch["bars"]:
        if bar["symbol"] != SYMBOL:
            continue
        close = float(bar["c"])
        ema.step(close)

    if state.warming_up or ema.value is None or close is None:
        return []
    seq = tradeable_seq
    tradeable_seq += 1

    # Latch the trend regime: above the band is long, below it is out.
    # Inside the band the previous regime stands, so noise does not flip us.
    upper = ema.value * (1.0 + BAND_BPS / 10000.0)
    lower = ema.value * (1.0 - BAND_BPS / 10000.0)
    if close > upper:
        regime_long = True
    elif close < lower:
        regime_long = False

    orders = []
    cash = state.cash

    # --- clip sleeve: one $200 clip at a time, every 10th bar, first 240 ---
    if clip[0] > 0:
        value = state.value(SYMBOL, clip[0])
        if (
            value * 10000 >= clip[1] * (10000 + CLIP_TP_BPS)
            or value * 10000 <= clip[1] * (10000 - CLIP_SL_BPS)
            or state.seq - clip_entry_seq >= CLIP_HOLD_BARS
        ):
            if value >= MIN_NOTIONAL:
                orders.extend(_sell(clip[0], "clip"))
            else:
                # A clip worth under $100 cannot be sold alone
                # (below_min_notional); empty the whole position instead,
                # and stop: the core is gone too.
                orders.extend(_sell_all())
                return orders
    elif (
        0 < seq < CLOCK_UNTIL_SEQ
        and seq % CLOCK_EVERY_BARS == 0
        and cash >= CLIP_NOTIONAL
    ):
        orders.extend(_buy(CLIP_NOTIONAL, "clip"))
        clip_entry_seq = state.seq
        cash -= CLIP_NOTIONAL

    # --- core sleeve ---
    if core[0] > 0:
        value = state.value(SYMBOL, core[0])
        if core_peak is None or value > core_peak:
            core_peak = value
        if (
            not regime_long
            or value * 10000 <= core[1] * (10000 - CORE_STOP_BPS)
            or (
                core_peak * 10000 >= core[1] * (10000 + TRAIL_ARM_BPS)
                and value * 10000 <= core_peak * (10000 - TRAIL_GIVEBACK_BPS)
            )
        ):
            # Exit on the first reason that fires, one clip at a time, so a
            # big position unwinds over a few bars instead of in one fill.
            # A remainder worth a clip or less is sold in full.
            qty = core[0]
            if value > TRANCHE * 12 // 10:
                qty = core[0] * TRANCHE // value
                if qty <= 0:
                    qty = core[0]
                if state.value(SYMBOL, qty) < MIN_NOTIONAL:
                    # Tranche too small to sell alone: empty the position.
                    orders.extend(_sell_all())
                    return orders
            orders.extend(_sell(qty, "core"))
        elif (
            regime_long
            and cash >= MIN_NOTIONAL + CLIP_NOTIONAL
            and value < MAX_CORE_TRANCHES * TRANCHE
        ):
            # Still long: keep scaling in, one clip per bar, until the cash
            # runs out -- but always leave $200 reserved for the next clip,
            # so the core never starves the trade-count sleeve of cash.
            orders.extend(_buy(min(cash, TRANCHE), "core"))
            cash -= min(cash, TRANCHE)
            if core_entry_seq is None:
                core_entry_seq = state.seq
    elif regime_long and cash >= MIN_NOTIONAL:
        orders.extend(_buy(min(cash, TRANCHE), "core"))
        cash -= min(cash, TRANCHE)
        core_entry_seq = state.seq
        core_peak = None

    return orders


if __name__ == "__main__":
    makefun_bars.run(on_batch)
