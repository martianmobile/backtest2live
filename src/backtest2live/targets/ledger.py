"""The paper ledger for `targets/v1`: one book, driven by bars.

This is the code that prices a target-position history. `bt2live targets replay`
drives it from the Binance public archive on your machine; the paper service
drives the same code, at the same package version, from its own receipt times.
So a paper record can be recomputed locally from the messages it stores.

The ledger has no clock, no network and no market-data source. The caller passes
in, for each event, the time and the prices:

    apply_targets(message, ts_ms, prices)   at the open of the bar the message trades on
    on_bar(symbol, ts_ms, open, mark_high, mark_low)   every 1-minute bar of a symbol with live stops
    apply_funding(symbol, ts_ms, rate, mark)   at each funding time
    settle(symbol, ts_ms, price)   when a contract is delisted
    flatten(ts_ms, prices)   the flatten command
    mark(marks), equity()   valuation
    checkpoint(), Ledger.restore(state)   stop and resume at any bar boundary

Rules (the contract's): a message is a full snapshot, so a held symbol missing
from it is closed. `weight` targets convert to quantity with the book's equity
and the fill price. A message for a new `as_of` re-sizes every symbol. A revision
of the same `as_of` trades only the symbols whose target changed from the message
applied before it: price drift or a fired stop does not re-size an unchanged
target. A target that could not trade because its symbol had no price is tried again
by the next revision, and after a flatten the next message sizes every symbol. A
change smaller than `min_trade_weight` of equity is skipped, except a close. Optional venue rules (off by default): quantities
round toward zero to a step, and an order below the venue minimum notional is
skipped unless it reduces, in which case a remainder below the minimum is
closed. A skipped change is not lost: targets are absolute, so the next message
that changes the target or starts a new `as_of` trades the accumulated difference.

Each message replaces every symbol's stop set, so a stop missing from it is
cancelled; a stop with the same id and fields keeps its quantity. Stops are reduce-only, trigger on
the 1-minute mark-price high or low, fill at the worse of the trigger and the
bar's trade-price open, and are spent once triggered: the same stop_id is not
re-armed. A stop already through its trigger at placement is not placed
(STOP_THROUGH_TRIGGER), as Binance rejects it. Funding is paid on the position held at the funding time.

Standard library only, and Python 3.9+, so the paper service and a laptop run
exactly this file.
"""

import math
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timedelta
from decimal import Decimal

LEDGER_VERSION = "ledger-v2"  # v2: a revision trades only the symbols whose target changed
DRIFT = 1e-5  # changes below this share of equity are re-sizing noise and raise no issue
MINUTE_MS = 60_000


@dataclass(frozen=True)
class CostModel:
    """Versioned cost settings. All in basis points of traded notional.

    Slippage is a half-spread chosen by the symbol's liquidity (quote volume of
    the prior UTC day; first bucket whose floor it reaches), plus a square-root
    impact term `impact_coef * sqrt(notional / quote_volume)` that only matters
    at larger size. A symbol with unknown liquidity takes the last bucket.
    """

    taker_bps: float = 5.0
    buckets: tuple = ((500e6, 1.0), (100e6, 3.0), (0.0, 8.0))
    impact_coef: float = 0.02
    version: str = "costs-v1"

    def slippage_bps(self, notional, quote_volume):
        if quote_volume is None or quote_volume <= 0:
            half_spread = self.buckets[-1][1]
            impact = 0.0
        else:
            half_spread = next((bps for floor, bps in self.buckets if quote_volume >= floor), self.buckets[-1][1])
            impact = self.impact_coef * math.sqrt(abs(notional) / quote_volume) * 1e4
        return half_spread + impact


@dataclass
class Stop:
    stop_id: str
    side: str  # "buy" reduces a short, "sell" reduces a long
    trigger_price: float
    qty: float
    spec: tuple  # (side, trigger_price, size, qty) as sent; same spec keeps qty


@dataclass(frozen=True)
class Fill:
    ts_ms: int
    symbol: str
    qty: float  # signed: + buy, - sell
    ref_price: float  # bar open, trigger or settlement price, before slippage
    price: float  # executed price, slippage included
    fee: float
    slippage: float  # cost of slippage in quote currency
    reason: str  # target, stop, flatten, settle
    message: str = ""  # as_of/revision of the message that caused it
    stop_id: str = ""


@dataclass(frozen=True)
class StopEvent:
    ts_ms: int
    symbol: str
    stop_id: str
    side: str
    trigger_price: float
    qty: float  # executed, unsigned; 0 when there was nothing on that side to reduce
    price: float
    note: str = ""


@dataclass(frozen=True)
class FundingEvent:
    ts_ms: int
    symbol: str
    rate: float
    mark: float
    position: float
    amount: float  # + received, - paid


@dataclass(frozen=True)
class Issue:
    ts_ms: int
    code: str
    symbol: str
    detail: str
    message: str = ""


def astuple_shallow(record):
    return tuple(getattr(record, f.name) for f in fields(record))


def _num(value, what):
    try:
        out = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{what} {value!r} is not a number")
    if not math.isfinite(out):
        raise ValueError(f"{what} {value!r} is not finite")
    return out


def normalize(message):
    """A targets/v1 message as a plain dict: accepts the JSON dict or the pydantic model."""
    if hasattr(message, "model_dump"):
        message = message.model_dump(by_alias=True, mode="json")
    if not isinstance(message, dict):
        raise TypeError("message must be a dict or a targets/v1 model")
    return message


def _day(as_of):
    """The date `as_of` names, however it is written: the contract also takes a midnight datetime or a Unix time."""
    try:
        seconds = float(as_of)
    except (TypeError, ValueError):
        return str(as_of)[:10]
    if abs(seconds) > 2e10:  # milliseconds, by the contract parser's own threshold
        seconds /= 1000
    return str((datetime(1970, 1, 1) + timedelta(seconds=seconds)).date())


def message_key(message):
    return f"{message.get('as_of')}/r{message.get('revision')}"


@dataclass
class Ledger:
    """One strategy's paper book. Quantities in base units, money in the quote currency (USDT)."""

    equity0: float = 100_000.0
    costs: CostModel = field(default_factory=CostModel)
    min_trade_weight: float = 0.0005
    steps: dict = field(default_factory=dict)  # symbol -> quantity step; rounded toward zero when given
    # Venue minimum order notional (quote currency): per symbol, else the default. 0 turns the rule off.
    # An opening or increasing order below it is skipped (BELOW_MIN_NOTIONAL); a reduction always trades,
    # and closes fully when what would remain is below it.
    min_notional: dict = field(default_factory=dict)
    default_min_notional: float = 0.0

    def __post_init__(self):
        self.cash = float(self.equity0)
        self.qty = {}
        self.last_mark = {}
        self.quote_volume = {}
        self.stops = {}  # symbol -> {stop_id: Stop}
        self.spent = {}  # symbol -> set of stop ids that have triggered
        self.applied = {}  # last message applied: {"day": [as_of, unit], "targets": {symbol: target}}
        self.fills = []
        self.stop_events = []
        self.funding = []
        self.issues = []
        self.fees = 0.0
        self.slippage = 0.0
        self.funding_total = 0.0

    # --- valuation -------------------------------------------------------

    def mark(self, marks):
        for sym, px in marks.items():
            if px is not None and px > 0:
                self.last_mark[sym] = float(px)

    def equity(self, marks=None):
        if marks:
            self.mark(marks)
        return self.cash + sum(q * self.last_mark.get(s, 0.0) for s, q in self.qty.items())

    def positions(self):
        return {s: q for s, q in self.qty.items() if q != 0}

    def live_stops(self):
        return {s: dict(v) for s, v in self.stops.items() if v}

    def set_liquidity(self, symbol, quote_volume):
        """Quote volume used for the symbol's slippage bucket (prior UTC day)."""
        self.quote_volume[symbol] = quote_volume

    # --- trading ---------------------------------------------------------

    def _round(self, symbol, qty):
        step = self.steps.get(symbol)
        if not step:
            return qty
        return math.copysign(math.floor(abs(qty) / step + 1e-9) * step, qty)

    def _trade(self, ts_ms, symbol, dq, ref_price, reason, message="", stop_id="", costs=True):
        if dq == 0:
            return None
        notional = abs(dq) * ref_price
        slip_bps = self.costs.slippage_bps(notional, self.quote_volume.get(symbol)) if costs else 0.0
        price = ref_price * (1 + math.copysign(slip_bps, dq) / 1e4)
        fee = abs(dq) * price * self.costs.taker_bps / 1e4 if costs else 0.0
        slip = notional * slip_bps / 1e4
        self.cash -= dq * price + fee
        self.fees += fee
        self.slippage += slip
        new = self.qty.get(symbol, 0.0) + dq
        self.qty[symbol] = 0.0 if abs(new) < 1e-12 * max(1.0, abs(dq)) else new
        fill = Fill(ts_ms, symbol, dq, ref_price, price, fee, slip, reason, message, stop_id)
        self.fills.append(fill)
        return fill

    def issue(self, ts_ms, code, symbol, detail, message=""):
        issue = Issue(ts_ms, code, symbol, detail, message)
        self.issues.append(issue)
        return issue

    def apply_targets(self, message, ts_ms, prices, marks=None):
        """Trade the book to a message at the open of bar `ts_ms`.

        `prices` holds that bar's trade-price open for every symbol in the message
        and every held symbol; a symbol missing from it cannot trade now, so it
        keeps its position and stops and gets a SYMBOL_NOT_TRADING warning.
        Returns the warnings raised by this message.
        """
        msg = normalize(message)
        key = message_key(msg)
        unit = msg.get("unit", "weight")
        if unit not in ("weight", "qty"):
            raise ValueError(f"unit {unit!r} is not weight or qty")
        prices = {s: float(p) for s, p in prices.items() if p is not None and p > 0}
        self.mark(marks if marks is not None else prices)
        equity = self.cash + sum(q * prices.get(s, self.last_mark.get(s, 0.0)) for s, q in self.qty.items())
        start = len(self.issues)
        day = [_day(msg.get("as_of")), unit]
        before = self.applied.get("targets", {}) if self.applied.get("day") == day else {}
        targets = {}

        wanted = {}
        for i, pos in enumerate(msg.get("positions", [])):
            wanted[pos["symbol"]] = pos
        for sym in self.qty:
            if sym not in wanted and self.qty[sym] != 0:
                wanted[sym] = {"symbol": sym, "target": 0, "stops": []}

        for sym in set(self.stops) - set(wanted):
            del self.stops[sym]  # flat and no longer named: its stops go with it

        for sym, pos in wanted.items():
            px = prices.get(sym)
            if px is None:
                self.issue(ts_ms, "SYMBOL_NOT_TRADING", sym, "no price at the fill bar; position and stops kept", key)
                if sym in before:
                    targets[sym] = before[sym]  # still the target the position was sized to
                continue
            target = _num(pos["target"], f"{sym} target")
            targets[sym] = str(pos["target"])
            if sym in before and Decimal(before[sym]) == Decimal(targets[sym]):
                self._replace_stops(ts_ms, sym, pos.get("stops") or [], unit, equity, px, key)
                continue  # a revision with the same target: the position stays as it is
            target_qty = target * equity / px if unit == "weight" else target
            target_qty = self._round(sym, target_qty)
            current = self.qty.get(sym, 0.0)
            min_notional = self.min_notional.get(sym, self.default_min_notional)
            reducing = target_qty * current >= 0 and abs(target_qty) < abs(current)
            if min_notional > 0 and reducing and 0 < abs(target_qty) * px < min_notional:
                target_qty = 0.0  # what would remain is below the venue minimum: close it fully
            dq = target_qty - current
            if dq != 0:
                change = abs(dq) * px / equity if equity > 0 else 0.0
                if target_qty != 0 and change < self.min_trade_weight:
                    if change >= DRIFT:  # smaller changes are only equity drift re-sizing a held weight
                        self.issue(ts_ms, "BELOW_MIN_TRADE", sym,
                                   f"change of {change:.6f} of equity is below {self.min_trade_weight}", key)
                elif not reducing and min_notional > 0 and abs(dq) * px < min_notional:
                    # the venue would refuse it; a later change of the target, or a new day, trades the difference
                    self.issue(ts_ms, "BELOW_MIN_NOTIONAL", sym,
                               f"order of {abs(dq) * px:.2f} is below the minimum notional {min_notional:g}", key)
                else:
                    self._trade(ts_ms, sym, dq, px, "target", key)
            self._replace_stops(ts_ms, sym, pos.get("stops") or [], unit, equity, px, key)
        self.applied = {"day": day, "targets": targets}
        return self.issues[start:]

    def _replace_stops(self, ts_ms, sym, specs, unit, equity, px, key):
        old = self.stops.get(sym, {})
        spent = self.spent.get(sym, set())
        new = {}
        for s in specs:
            sid = s["stop_id"]
            if sid in spent:
                self.issue(ts_ms, "STOP_ALREADY_FIRED", sym, f"stop {sid} has triggered before and is not re-armed",
                            key)
                continue
            spec = (s["side"], str(s["trigger_price"]), str(s.get("size")), str(s.get("qty")))
            if sid in old and old[sid].spec == spec:
                new[sid] = old[sid]
                continue
            trigger = _num(s["trigger_price"], f"{sym} stop {sid} trigger")
            mark = self.last_mark.get(sym)
            if mark is not None and ((s["side"] == "buy" and mark >= trigger) or (s["side"] == "sell" and mark <= trigger)):
                # Binance rejects a stop that would trigger immediately; so does the ledger.
                self.issue(ts_ms, "STOP_THROUGH_TRIGGER", sym,
                           f"stop {sid} ({s['side']} at {trigger}) is already through its trigger (mark {mark}); "
                           "not placed", key)
                continue
            if s.get("qty") is not None:
                qty = _num(s["qty"], f"{sym} stop {sid} qty")
            else:
                size = _num(s["size"], f"{sym} stop {sid} size")
                qty = size * equity / px if unit == "weight" else size
            new[sid] = Stop(sid, s["side"], trigger, abs(self._round(sym, qty)), spec)
            held = self.qty.get(sym, 0.0)
            if (s["side"] == "buy" and held >= 0) or (s["side"] == "sell" and held <= 0):
                self.issue(ts_ms, "STOP_INACTIVE_WRONG_SIDE", sym,
                            f"stop {sid} ({s['side']}) cannot reduce the position", key)
        self.stops[sym] = new

    def on_bar(self, symbol, ts_ms, open_price, mark_high, mark_low):
        """Check `symbol`'s stops on one 1-minute bar. Returns the stop events."""
        live = self.stops.get(symbol)
        if not live:
            return []
        hit = [s for s in live.values()
               if (s.side == "buy" and mark_high >= s.trigger_price) or (s.side == "sell" and mark_low <= s.trigger_price)]
        # The price path reaches the nearest trigger first.
        hit.sort(key=lambda s: s.trigger_price if s.side == "buy" else -s.trigger_price)
        events = []
        for s in hit:
            del live[s.stop_id]
            self.spent.setdefault(symbol, set()).add(s.stop_id)
            held = self.qty.get(symbol, 0.0)
            ref = max(s.trigger_price, open_price) if s.side == "buy" else min(s.trigger_price, open_price)
            available = -held if s.side == "buy" else held
            qty = min(s.qty, max(available, 0.0))
            note = "" if qty > 0 else "nothing on that side to reduce"
            if qty > 0:
                fill = self._trade(ts_ms, symbol, qty if s.side == "buy" else -qty, ref, "stop", stop_id=s.stop_id)
                ref = fill.price
            ev = StopEvent(ts_ms, symbol, s.stop_id, s.side, s.trigger_price, qty, ref, note)
            self.stop_events.append(ev)
            events.append(ev)
        return events

    def apply_funding(self, symbol, ts_ms, rate, mark):
        held = self.qty.get(symbol, 0.0)
        if held == 0:
            return None
        amount = -held * float(mark) * float(rate)
        self.cash += amount
        self.funding_total += amount
        ev = FundingEvent(ts_ms, symbol, float(rate), float(mark), held, amount)
        self.funding.append(ev)
        return ev

    def settle(self, symbol, ts_ms, price, reason="settle"):
        """Close a position at a settlement price, with no fee or slippage, and cancel its stops."""
        self.stops.pop(symbol, None)
        return self._trade(ts_ms, symbol, -self.qty.get(symbol, 0.0), float(price), reason, costs=False)

    def flatten(self, ts_ms, prices):
        """The flatten command: close every position at `prices` and cancel every stop."""
        out = []
        for sym in list(self.qty):
            if self.qty[sym] == 0:
                continue
            px = prices.get(sym)
            if px is None:
                self.issue(ts_ms, "SYMBOL_NOT_TRADING", sym, "no price at the fill bar; cannot flatten")
                continue
            out.append(self._trade(ts_ms, sym, -self.qty[sym], float(px), "flatten"))
        self.stops = {}
        self.applied = {}
        return out

    # --- resume ------------------------------------------------------------

    _RECORDS = (("fills", Fill), ("stop_events", StopEvent), ("funding", FundingEvent), ("issues", Issue))

    def checkpoint(self, history=True):
        """The ledger as a JSON-safe dict. Ledger.restore(checkpoint) continues exactly where this left off.

        history=False leaves out the fills, stop events, funding and issues so far (a caller that stores
        those itself); the restored ledger then starts with empty record lists and the same state.
        """
        out = {
            "ledger": LEDGER_VERSION,
            "equity0": self.equity0,
            "costs": {k: [list(b) for b in v] if k == "buckets" else v for k, v in asdict(self.costs).items()},
            "min_trade_weight": self.min_trade_weight,
            "steps": dict(self.steps),
            "min_notional": dict(self.min_notional),
            "default_min_notional": self.default_min_notional,
            "cash": self.cash,
            "qty": dict(self.qty),
            "last_mark": dict(self.last_mark),
            "quote_volume": dict(self.quote_volume),
            "stops": {s: [[st.stop_id, st.side, st.trigger_price, st.qty, list(st.spec)] for st in v.values()]
                      for s, v in self.stops.items()},
            "spent": {s: sorted(v) for s, v in self.spent.items()},
            "applied": dict(self.applied),
            "fees": self.fees,
            "slippage": self.slippage,
            "funding_total": self.funding_total,
        }
        for name, _ in self._RECORDS:
            out[name] = [list(astuple_shallow(r)) for r in getattr(self, name)] if history else []
        return out

    @classmethod
    def restore(cls, data):
        if data.get("ledger") != LEDGER_VERSION:
            raise ValueError(f"checkpoint is from {data.get('ledger')!r}, this is {LEDGER_VERSION}")
        costs = dict(data["costs"])
        costs["buckets"] = tuple(tuple(b) for b in costs["buckets"])
        led = cls(equity0=data["equity0"], costs=CostModel(**costs), min_trade_weight=data["min_trade_weight"],
                  steps=dict(data["steps"]), min_notional=dict(data.get("min_notional", {})),
                  default_min_notional=data.get("default_min_notional", 0.0))
        led.cash = data["cash"]
        led.qty = dict(data["qty"])
        led.last_mark = dict(data["last_mark"])
        led.quote_volume = dict(data["quote_volume"])
        led.stops = {s: {r[0]: Stop(r[0], r[1], r[2], r[3], tuple(r[4])) for r in v} for s, v in data["stops"].items()}
        led.spent = {s: set(v) for s, v in data["spent"].items()}
        led.applied = dict(data["applied"])
        led.fees, led.slippage, led.funding_total = data["fees"], data["slippage"], data["funding_total"]
        for name, kind in cls._RECORDS:
            setattr(led, name, [kind(*r) for r in data[name]])
        return led

    def summary(self):
        return {
            "ledger": LEDGER_VERSION,
            "costs": asdict(self.costs),
            "equity0": self.equity0,
            "equity": self.equity(),
            "fees": self.fees,
            "slippage": self.slippage,
            "funding": self.funding_total,
            "venue_rules": {"steps": len(self.steps), "min_notional": len(self.min_notional),
                            "default_min_notional": self.default_min_notional},
            "fills": len(self.fills),
            "stop_events": len(self.stop_events),
        }
