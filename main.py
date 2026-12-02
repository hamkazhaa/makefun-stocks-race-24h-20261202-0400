"""Crosswind Rotation — relative-momentum rotation across four tokenized stocks.

Trades NVDAX / QQQX / SPYX / TSLAX on 1-minute bars (agent-fun/bars-replay/v1).

Idea: rotate capital into whichever assets show the strongest relative momentum
(cross-sectional rank of trailing 60-minute and 240-minute returns) with positive
absolute momentum, sized inverse to volatility, and step aside when the whole
basket turns risk-off or the equity drawdown brake trips. Exits on momentum
decay, a cross-sectional rank collapse, a trailing stop, or a stale position.

Stdlib only. Deterministic: no RNG, no wall clock, no network, no environment
reads; every threshold is a constant below. All money math is integer
micro-USDC; indicator math is float log-returns (same result every run).
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOLS = ("NVDAX", "QQQX", "SPYX", "TSLAX")

# Tunable parameters (grid-searched on the dev window + 4h walk-forward blocks;
# chosen values recorded in BUILD_LOG.md).
PARAMS = {
    "entry_min_r60": 0.0035,   # min trailing-60m log-return to enter
    "noise_mult": 1.0,         # entry also needs R60 > mult * sigma * sqrt(60)
    "entry_size": 0.50,        # base fraction of equity per entry
    "leg1_frac": 0.6,          # first leg buys this fraction of the target size
    "add_after": 20,           # bars after entry before the second leg may buy
    "tp1": 0.015,              # partial take-profit from entry price (0 = disabled)
    "tp1_frac": 0.5,           # fraction of the position sold at tp1
    "trail_stop": 0.010,       # trailing stop from peak close since entry
    "take_profit": 0.02,      # full take profit from entry fill price (0 = disabled)
    "max_hold": 360,           # max bars held before a stale-position exit
    "warmup": 240,             # bars of history before first trade
    "min_hold": 15,            # min bars held (except trailing stop / emergency)
    "cooldown": 30,            # bars after an exit before re-entering same asset
    "max_positions": 4,        # max open positions at once
    "max_new_per_bar": 2,      # max new entries per bar
    "exit_r60": -0.0015,       # exit when trailing-60m return falls below this
    "riskoff_basket": -0.008,  # basket 60m return below this: no new entries
    "emergency_basket": -0.015,  # basket 60m return below this: close everything
    "vol_cap_mult": 2.5,       # entry blocked when sigma > mult * median sigma
    "dd_half": 0.08,           # drawdown above this: halve entry size
    "dd_stop": 0.15,           # drawdown above this: stop new entries (latched)
    "dd_resume": 0.10,         # drawdown below this: resume entries
    "buy_slip_bps": 150,       # max slippage vs latest close, buys
    "sell_slip_bps": 500,      # max slippage vs latest close, sells
}

WARMUP = PARAMS["warmup"]


def _logret(now, then):
    return math.log(now / then)


def _mean(xs):
    return math.fsum(xs) / len(xs)


def _std(xs):
    m = _mean(xs)
    return math.sqrt(math.fsum((x - m) * (x - m) for x in xs) / len(xs))


def _median(xs):
    s = sorted(xs)
    n = len(s)
    mid = n // 2
    if n % 2:
        return s[mid]
    return (s[mid - 1] + s[mid]) / 2.0


class Tracker:
    """Per-symbol state the bot keeps itself (fills drive entries/exits)."""

    def __init__(self):
        self.closes = []          # int closes, oldest first
        self.sigma_hist = []      # trailing-240m sigma per bar
        self.entry_seq = None     # seq of the buy fill that opened the position
        self.entry_price = 0      # fill price of the buy that opened the position
        self.peak = 0             # highest close since entry
        self.added = False        # second leg already bought
        self.partial_done = False  # tp1 partial exit already taken
        self.last_exit_seq = -10 ** 9
        self.rank4_streak = 0     # consecutive bars ranked last on R60


def on_batch(state, batch):
    tr = state.__dict__.setdefault("_tr", {s: Tracker() for s in SYMBOLS})
    peak_eq = state.__dict__.setdefault("_peak_eq", state.equity)
    dd_blocked = state.__dict__.get("_dd_blocked", False)

    # --- 1. Fold in the fills of the orders decided on the previous batch.
    for f in batch.get("fills", []):
        if f.get("status") != "filled":
            continue
        sym = f["symbol"]
        t = tr.get(sym)
        if t is None:
            continue
        if f["side"] == "buy":
            if t.entry_seq is None:
                t.entry_seq = state.seq
                t.entry_price = int(f["price"])
                t.peak = state.close(sym) or 0
                t.added = False
                t.partial_done = False
            else:
                t.added = True
            t.rank4_streak = 0
        elif f["side"] == "sell":
            # A partial sell leaves the position open; only a full exit resets.
            held = state.positions.get(sym)
            if held is None or held.qty <= 0:
                t.entry_seq = None
                t.entry_price = 0
                t.peak = 0
                t.added = False
                t.partial_done = False
                t.last_exit_seq = state.seq
            t.rank4_streak = 0

    # --- 2. Append this batch's closes.
    for bar in batch.get("bars", []):
        sym = bar["symbol"]
        if sym in tr:
            tr[sym].closes.append(int(bar["c"]))

    if state.warming_up:
        return []
    n = len(tr[SYMBOLS[0]].closes)
    if n < WARMUP + 1:  # R240 needs 241 closes
        return []
    if any(len(tr[s].closes) < WARMUP + 1 for s in SYMBOLS):
        return []

    # --- 3. Indicators per symbol.
    r60 = {}
    r240 = {}
    r15 = {}
    sigma = {}
    med_sigma = {}
    for s in SYMBOLS:
        c = tr[s].closes
        r15[s] = _logret(c[-1], c[-16])
        r60[s] = _logret(c[-1], c[-61])
        r240[s] = _logret(c[-1], c[-241])
        rets = [_logret(c[i], c[i - 1]) for i in range(n - 240, n)]
        sg = _std(rets)
        sigma[s] = sg
        tr[s].sigma_hist.append(sg)
        if len(tr[s].sigma_hist) > 1440:
            tr[s].sigma_hist.pop(0)
        med_sigma[s] = _median(tr[s].sigma_hist)

    # Cross-sectional ranks (0 = strongest).
    rank60 = {s: r for r, s in
              enumerate(sorted(SYMBOLS, key=lambda s: (-r60[s], s)))}
    rank240 = {s: r for r, s in
               enumerate(sorted(SYMBOLS, key=lambda s: (-r240[s], s)))}
    basket_r60 = _mean([r60[s] for s in SYMBOLS])

    # --- 4. Equity peak / drawdown brake.
    if state.equity > peak_eq:
        peak_eq = state.equity
    state.__dict__["_peak_eq"] = peak_eq
    dd = (peak_eq - state.equity) / peak_eq if peak_eq > 0 else 0.0
    if dd > PARAMS["dd_stop"]:
        dd_blocked = True
    elif dd < PARAMS["dd_resume"]:
        dd_blocked = False
    state.__dict__["_dd_blocked"] = dd_blocked

    orders = []

    # --- 5. Exits (sells first so a freed slot is visible to entries).
    emergency = basket_r60 < PARAMS["emergency_basket"]
    for s in SYMBOLS:
        held = state.positions.get(s)
        if held is None or held.qty <= 0:
            continue
        t = tr[s]
        close = state.close(s)
        if close is None:
            continue
        if t.entry_seq is not None and close > t.peak:
            t.peak = close
        age = state.seq - t.entry_seq if t.entry_seq is not None else 10 ** 9
        if rank60[s] == len(SYMBOLS) - 1:
            t.rank4_streak += 1
        else:
            t.rank4_streak = 0
        sell = False
        if emergency:
            sell = True
        elif t.entry_seq is not None and t.peak > 0 and \
                (t.peak - close) / t.peak >= PARAMS["trail_stop"]:
            sell = True  # trailing stop: no min-hold
        elif (PARAMS["take_profit"] > 0 and t.entry_price > 0
                and (close - t.entry_price) / t.entry_price
                >= PARAMS["take_profit"]):
            sell = True  # take profit: no min-hold
        elif age >= PARAMS["min_hold"]:
            if r60[s] < PARAMS["exit_r60"]:
                sell = True
            elif t.rank4_streak >= 10:
                sell = True
            elif age > PARAMS["max_hold"]:
                sell = True
        if sell:
            orders.append({"side": "sell", "symbol": s, "qty": held.qty,
                           "max_slippage_bps": PARAMS["sell_slip_bps"]})
        elif (not t.partial_done and PARAMS["tp1"] > 0
                and t.entry_price > 0 and age >= PARAMS["min_hold"]
                and (close - t.entry_price) / t.entry_price >= PARAMS["tp1"]):
            # Scale out: sell part of the position, let the rest ride.
            q = int(held.qty * PARAMS["tp1_frac"])
            if q > 0 and q < held.qty:
                orders.append({"side": "sell", "symbol": s, "qty": q,
                               "max_slippage_bps": PARAMS["sell_slip_bps"]})
                t.partial_done = True

    # --- 6. Entries: scale in (leg 1 of a new position, or leg 2 of a
    # position whose momentum is still strong), then new positions.
    size_factor = 0.5 if dd > PARAMS["dd_half"] else 1.0
    cash_left = state.cash
    if not emergency and not dd_blocked and basket_r60 >= PARAMS["riskoff_basket"]:
        # Leg 2: add to a position whose momentum is still strong.
        for s in SYMBOLS:
            held = state.positions.get(s)
            if held is None or held.qty <= 0:
                continue
            if any(o["side"] == "sell" and o["symbol"] == s for o in orders):
                continue
            t = tr[s]
            if t.entry_seq is None or t.added:
                continue
            if state.seq - t.entry_seq < PARAMS["add_after"]:
                continue
            if rank60[s] > 1 or r240[s] <= 0:
                continue
            noise = sigma[s] * math.sqrt(60.0)
            if r60[s] <= max(PARAMS["entry_min_r60"],
                           PARAMS["noise_mult"] * noise):
                continue
            target = int(PARAMS["entry_size"] * state.equity * size_factor)
            notional = int(target * (1.0 - PARAMS["leg1_frac"]))
            cap = int(0.40 * state.equity)
            if notional > cap:
                notional = cap
            room = state.weight_room(s)
            if notional > room:
                notional = room
            if notional > cash_left:
                notional = cash_left
            if notional < 1_000_000:
                continue
            orders.append({"side": "buy", "symbol": s,
                           "notional_quote_units": notional,
                           "max_slippage_bps": PARAMS["buy_slip_bps"]})
            cash_left -= notional
    n_open = sum(1 for s in SYMBOLS
                 if state.positions.get(s) is not None
                 and state.positions[s].qty > 0
                 and not any(o["side"] == "sell" and o["symbol"] == s for o in orders))
    if (not emergency and not dd_blocked
            and basket_r60 >= PARAMS["riskoff_basket"]
            and n_open < PARAMS["max_positions"]):
        # Candidates: top-2 on R60, positive R240, momentum above noise,
        # volatility not extreme, no position, cooled down.
        cands = []
        for s in SYMBOLS:
            if state.positions.get(s) is not None and state.positions[s].qty > 0:
                continue
            if any(o["side"] == "sell" and o["symbol"] == s for o in orders):
                continue
            if rank60[s] > 1:
                continue
            if r240[s] <= 0:
                continue
            noise = sigma[s] * math.sqrt(60.0)
            if r60[s] <= max(PARAMS["entry_min_r60"],
                           PARAMS["noise_mult"] * noise):
                continue
            if sigma[s] >= PARAMS["vol_cap_mult"] * med_sigma[s]:
                continue
            if state.seq - tr[s].last_exit_seq < PARAMS["cooldown"]:
                continue
            cands.append(s)
        # Strongest momentum first; at most max_new_per_bar.
        cands.sort(key=lambda s: (-r60[s], s))
        cands = cands[:PARAMS["max_new_per_bar"]]
        if cands:
            inv = {s: (1.0 / sigma[s] if sigma[s] > 0 else 1.0) for s in cands}
            mean_inv = _mean(list(inv.values()))
            for s in cands:
                if n_open >= PARAMS["max_positions"]:
                    break
                scale = inv[s] / mean_inv
                if scale > 1.6:
                    scale = 1.6
                elif scale < 0.6:
                    scale = 0.6
                notional = int(PARAMS["entry_size"] * state.equity
                               * scale * size_factor * PARAMS["leg1_frac"])
                cap = int(0.40 * state.equity)
                if notional > cap:
                    notional = cap
                room = state.weight_room(s)
                if notional > room:
                    notional = room
                if notional > cash_left:
                    notional = cash_left
                if notional < 1_000_000:
                    continue
                orders.append({"side": "buy", "symbol": s,
                               "notional_quote_units": notional,
                               "max_slippage_bps": PARAMS["buy_slip_bps"]})
                cash_left -= notional
                n_open += 1

    return orders


makefun_bars.run(on_batch)
