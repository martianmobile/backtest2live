"""The targets/v1 paper ledger, the replay loop and the comparison. Standard library only, no network."""

import json
from pathlib import Path
from datetime import date, timedelta

import pytest

from backtest2live import cli
from backtest2live.targets import compare as cmp
from backtest2live.targets import replay as rp
from backtest2live.targets.data import DayBars, Missing, day_start_ms
from backtest2live.targets.ledger import CostModel, Ledger

FREE = CostModel(taker_bps=0.0, buckets=((0.0, 0.0),), impact_coef=0.0)
T0 = day_start_ms(date(2026, 11, 1))


def msg(as_of="2026-11-01", revision=1, sent_at="2026-11-01T00:10:00Z", unit="weight", **targets):
    positions = []
    for sym, t in targets.items():
        if isinstance(t, tuple):
            positions.append({"symbol": sym, "target": str(t[0]), "stops": t[1]})
        else:
            positions.append({"symbol": sym, "target": str(t)})
    return {"schema": "targets/v1", "strategy_id": "s1", "venue": "binance-usdm", "as_of": as_of,
            "revision": revision, "sent_at": sent_at, "config_version": "c1", "unit": unit,
            "position_count": len(positions), "positions": positions}


def stop(sid, side, trigger, size):
    return {"stop_id": sid, "side": side, "trigger_price": str(trigger), "size": str(size)}


# --- ledger -----------------------------------------------------------------

def test_weight_converts_with_equity_and_fill_price_and_charges_costs():
    led = Ledger(costs=CostModel(taker_bps=5.0, buckets=((0.0, 2.0),), impact_coef=0.0))
    led.apply_targets(msg(ETHUSDT="0.5"), T0, {"ETHUSDT": 2000.0})
    f = led.fills[0]
    assert f.qty == pytest.approx(25.0)  # 0.5 * 100000 / 2000
    assert f.price == pytest.approx(2000.0 * 1.0002)
    assert f.fee == pytest.approx(25.0 * f.price * 0.0005)
    assert led.equity({"ETHUSDT": 2000.0}) == pytest.approx(100_000 - f.fee - 25.0 * 2000.0 * 0.0002)


def test_symbol_missing_from_next_message_is_closed_and_short_is_negative():
    led = Ledger(costs=FREE)
    led.apply_targets(msg(ETHUSDT="0.5", BTCUSDT="-0.25"), T0, {"ETHUSDT": 2000.0, "BTCUSDT": 50_000.0})
    assert led.positions() == {"ETHUSDT": pytest.approx(25.0), "BTCUSDT": pytest.approx(-0.5)}
    led.apply_targets(msg(revision=2, ETHUSDT="0.5"), T0 + 60_000, {"ETHUSDT": 2000.0, "BTCUSDT": 40_000.0})
    assert "BTCUSDT" not in led.positions()
    assert led.equity({"ETHUSDT": 2000.0}) == pytest.approx(105_000.0)  # short 0.5 BTC gained 5000


def test_symbol_without_price_keeps_position_and_warns():
    led = Ledger(costs=FREE)
    led.apply_targets(msg(ETHUSDT="0.5"), T0, {"ETHUSDT": 2000.0})
    issues = led.apply_targets(msg(revision=2), T0 + 60_000, {})
    assert [i.code for i in issues] == ["SYMBOL_NOT_TRADING"]
    assert led.positions() == {"ETHUSDT": pytest.approx(25.0)}


def test_small_change_skipped_but_close_always_trades():
    led = Ledger(costs=FREE, min_trade_weight=0.001)
    led.apply_targets(msg(ETHUSDT="0.0004"), T0, {"ETHUSDT": 2000.0})
    assert led.fills == [] and led.issues[0].code == "BELOW_MIN_TRADE"
    led.apply_targets(msg(revision=2, ETHUSDT="0.5"), T0, {"ETHUSDT": 2000.0})
    led.apply_targets(msg(revision=3, ETHUSDT="0.5004"), T0, {"ETHUSDT": 2000.0})
    assert len(led.fills) == 1
    led.apply_targets(msg(revision=4, ETHUSDT="0"), T0, {"ETHUSDT": 2000.0})
    assert led.positions() == {}


def test_qty_unit_and_step_rounding_toward_zero():
    led = Ledger(costs=FREE, steps={"ETHUSDT": 0.01})
    led.apply_targets(msg(unit="qty", ETHUSDT="-1.239"), T0, {"ETHUSDT": 2000.0})
    assert led.positions()["ETHUSDT"] == pytest.approx(-1.23)


def test_stop_triggers_on_mark_fills_at_worse_of_trigger_and_open_and_is_spent():
    led = Ledger(costs=FREE)
    led.apply_targets(msg(XYZUSDT=("-0.02", [stop("lot1", "buy", 2.10, 0.01)])), T0, {"XYZUSDT": 2.0})
    assert led.positions()["XYZUSDT"] == pytest.approx(-1000.0)
    assert led.on_bar("XYZUSDT", T0 + 60_000, 2.05, mark_high=2.09, mark_low=2.0) == []
    ev = led.on_bar("XYZUSDT", T0 + 120_000, 2.05, mark_high=2.15, mark_low=2.0)
    assert ev[0].qty == pytest.approx(500.0) and ev[0].price == pytest.approx(2.10)
    assert led.positions()["XYZUSDT"] == pytest.approx(-500.0)
    # gapped through: fills at the open, which is worse than the trigger
    led.apply_targets(msg(revision=2, XYZUSDT=("-0.01", [stop("lot2", "buy", 2.2, 0.01)])), T0 + 180_000,
                      {"XYZUSDT": 2.1})
    ev = led.on_bar("XYZUSDT", T0 + 240_000, 2.5, mark_high=2.6, mark_low=2.45)
    assert ev[0].price == pytest.approx(2.5)
    # resending a fired stop does not re-arm it
    issues = led.apply_targets(msg(revision=3, XYZUSDT=("-0.01", [stop("lot1", "buy", 2.10, 0.01)])),
                               T0 + 300_000, {"XYZUSDT": 2.5})
    assert "STOP_ALREADY_FIRED" in [i.code for i in issues]
    assert led.live_stops() == {}


def test_stops_are_reduce_only_and_never_flip():
    led = Ledger(costs=FREE)
    stops = [stop("a", "sell", 1900, 0.3), stop("b", "sell", 1800, 0.3)]
    led.apply_targets(msg(ETHUSDT=("0.4", stops)), T0, {"ETHUSDT": 2000.0})  # long 20; stops 15 + 15
    events = led.on_bar("ETHUSDT", T0 + 60_000, 1950.0, mark_high=1960.0, mark_low=1700.0)
    assert [e.stop_id for e in events] == ["a", "b"]  # nearest trigger first
    assert events[0].qty == pytest.approx(15.0) and events[1].qty == pytest.approx(5.0)
    assert led.positions() == {}


def test_stop_on_wrong_side_warns_and_does_nothing_when_hit():
    led = Ledger(costs=FREE)
    issues = led.apply_targets(msg(ETHUSDT=("0.4", [stop("a", "buy", 2100, 0.1)])), T0, {"ETHUSDT": 2000.0})
    assert [i.code for i in issues] == ["STOP_INACTIVE_WRONG_SIDE"]
    ev = led.on_bar("ETHUSDT", T0 + 60_000, 2050.0, mark_high=2200.0, mark_low=2040.0)
    assert ev[0].qty == 0 and led.positions()["ETHUSDT"] == pytest.approx(20.0)


def test_unchanged_stop_keeps_its_quantity_and_changed_stop_is_resized():
    led = Ledger(costs=FREE)
    led.apply_targets(msg(ETHUSDT=("0.4", [stop("a", "sell", 1500, 0.2)])), T0, {"ETHUSDT": 2000.0})
    q = led.live_stops()["ETHUSDT"]["a"].qty
    led.apply_targets(msg(revision=2, ETHUSDT=("0.4", [stop("a", "sell", 1500, 0.2)])), T0, {"ETHUSDT": 4000.0})
    assert led.live_stops()["ETHUSDT"]["a"].qty == q
    led.apply_targets(msg(revision=3, ETHUSDT=("0.4", [stop("a", "sell", 1600, 0.2)])), T0, {"ETHUSDT": 4000.0})
    assert led.live_stops()["ETHUSDT"]["a"].qty != q
    led.apply_targets(msg(revision=4, ETHUSDT="0.4"), T0, {"ETHUSDT": 4000.0})
    assert led.live_stops() == {}


def test_funding_long_pays_positive_rate_short_receives():
    led = Ledger(costs=FREE)
    led.apply_targets(msg(ETHUSDT="0.5", BTCUSDT="-0.5"), T0, {"ETHUSDT": 2000.0, "BTCUSDT": 50_000.0})
    a = led.apply_funding("ETHUSDT", T0, 0.0001, 2000.0)
    b = led.apply_funding("BTCUSDT", T0, 0.0001, 50_000.0)
    assert a.amount == pytest.approx(-5.0) and b.amount == pytest.approx(5.0)
    assert led.apply_funding("SOLUSDT", T0, 0.0001, 100.0) is None


def test_message_model_is_accepted_through_model_dump():
    class Model:
        def model_dump(self, by_alias, mode):
            assert by_alias and mode == "json"
            return msg(ETHUSDT="0.5")

    led = Ledger(costs=FREE)
    led.apply_targets(Model(), T0, {"ETHUSDT": 2000.0})
    assert led.positions() == {"ETHUSDT": pytest.approx(25.0)}


# --- replay loop ---------------------------------------------------------------

class FakeMarket:
    """Flat bars per symbol and day, with optional per-minute overrides and funding."""

    def __init__(self, prices, funding=None, missing=()):
        self.prices = prices  # {symbol: {date: price}} or {symbol: price}
        self.funding_rows = funding or {}
        self.missing = set(missing)
        self.notes = []

    def _price(self, sym, day):
        p = self.prices[sym]
        return p[day] if isinstance(p, dict) else p

    def day(self, sym, day):
        if (sym, day) in self.missing or sym not in self.prices:
            raise Missing(sym)
        try:
            px = self._price(sym, day)
        except KeyError:
            raise Missing(sym)
        b = DayBars()
        for m in range(1440):
            for name in ("open", "high", "low", "close", "mark_open", "mark_high", "mark_low", "mark_close"):
                getattr(b, name)[m] = px
            b.quote_volume[m] = 1e6
        return b

    def funding(self, sym, month):
        return self.funding_rows.get(sym, [])


def write_jsonl(tmp_path, rows, name="m.jsonl"):
    path = tmp_path / name
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return str(path)


def test_fill_bar_is_the_first_bar_after_sent_at():
    assert rp.fill_bar(rp.parse_time("2026-12-08T00:12:30Z")) == rp.parse_time("2026-12-08T00:13:00Z")
    assert rp.fill_bar(rp.parse_time("2026-12-08T00:10:00Z")) == rp.parse_time("2026-12-08T00:11:00Z")


def test_load_events_dedupes_resends_and_rejects_conflicts(tmp_path):
    a = msg(ETHUSDT="0.5")
    b = msg(ETHUSDT="0.6")  # same as_of and revision, different body
    c = {"command": "flatten", "command_id": "x1", "strategy_id": "s1", "sent_at": "2026-11-01T05:00:00Z"}
    events, rejected = rp.load_events(write_jsonl(tmp_path, [a, a, b, c]), log=lambda s: None)
    assert [k for _, k, _ in events] == ["targets", "command"]
    assert rejected[0][0] == 3


def test_replay_prices_daily_equity_and_funding(tmp_path):
    d0 = date(2026, 11, 1)
    prices = {"ETHUSDT": {d0 + timedelta(days=i): 2000.0 + 100 * i for i in range(4)}}
    funding = {"ETHUSDT": [(day_start_ms(d0 + timedelta(days=1)) + 8 * 3_600_000, 0.0001)]}
    rows = [msg(as_of=str(d0), sent_at=f"{d0}T00:10:00Z", ETHUSDT="0.5")]
    events, _ = rp.load_events(write_jsonl(tmp_path, rows), log=lambda s: None)
    led = Ledger(costs=FREE)
    daily = rp.replay(events, FakeMarket(prices, funding), led, end_day=d0 + timedelta(days=2), log=lambda s: None)
    assert [d for d, _ in daily] == [d0, d0 + timedelta(days=1), d0 + timedelta(days=2)]
    assert daily[0][1] == pytest.approx(100_000.0)
    # long 25 ETH: +100 a day, minus funding 25 * 2100 * 0.0001 on day 2
    assert daily[1][1] == pytest.approx(102_500.0 - 5.25)
    assert daily[2][1] == pytest.approx(105_000.0 - 5.25)


def test_replay_settles_a_symbol_whose_data_stops(tmp_path):
    d0 = date(2026, 11, 1)
    prices = {"XYZUSDT": {d0: 2.0}}
    events, _ = rp.load_events(write_jsonl(tmp_path, [msg(XYZUSDT="0.1")]), log=lambda s: None)
    led = Ledger(costs=FREE)
    rp.replay(events, FakeMarket(prices), led, end_day=d0 + timedelta(days=1), log=lambda s: None)
    assert led.positions() == {} and led.fills[-1].reason == "settle"
    assert "NO_DATA_SETTLED" in [i.code for i in led.issues]


def test_flatten_pause_resume(tmp_path):
    d0 = date(2026, 11, 1)
    rows = [
        msg(sent_at="2026-11-01T00:10:00Z", ETHUSDT="0.5"),
        {"command": "flatten", "command_id": "f", "strategy_id": "s1", "sent_at": "2026-11-01T01:00:00Z"},
        {"command": "pause", "command_id": "p", "strategy_id": "s1", "sent_at": "2026-11-01T02:00:00Z"},
        msg(revision=2, sent_at="2026-11-01T03:00:00Z", ETHUSDT="0.3"),
        {"command": "resume", "command_id": "r", "strategy_id": "s1", "sent_at": "2026-11-01T04:00:00Z"},
    ]
    events, _ = rp.load_events(write_jsonl(tmp_path, rows), log=lambda s: None)
    led = Ledger(costs=FREE)
    rp.replay(events, FakeMarket({"ETHUSDT": 2000.0}), led, end_day=d0, log=lambda s: None)
    assert [f.reason for f in led.fills] == ["flatten" if i == 1 else "target" for i in range(3)]
    assert led.fills[-1].ts_ms == rp.parse_time("2026-11-01T04:01:00Z")
    assert led.positions()["ETHUSDT"] == pytest.approx(15.0)


# --- comparison and command line ------------------------------------------------

def _history(tmp_path, n=8):
    d0 = date(2026, 11, 1)
    prices = {"ETHUSDT": {d0 + timedelta(days=i): 2000.0 * (1 + 0.01 * ((i * 7) % 5 - 2)) for i in range(n + 1)}}
    rows = [msg(as_of=str(d0 + timedelta(days=i)), sent_at=f"{d0 + timedelta(days=i)}T00:10:00Z",
                ETHUSDT="0.5" if i % 2 else "-0.5") for i in range(n)]
    return d0, prices, write_jsonl(tmp_path, rows)


def test_compare_reproduced_when_returns_match_and_divergent_when_not(tmp_path):
    d0, prices, path = _history(tmp_path)
    events, _ = rp.load_events(path, log=lambda s: None)
    led = Ledger(costs=FREE)
    daily = rp.replay(events, FakeMarket(prices), led, log=lambda s: None)
    ours = cmp.returns_from_equity(daily, 100_000.0)
    same = cmp.compare(ours, dict(ours), led, 100_000.0)
    assert same["verdict"] == "REPRODUCED" and same["gap"] == pytest.approx(0.0)
    flipped = cmp.compare(ours, {d: -r for d, r in ours.items()}, led, 100_000.0)
    assert flipped["verdict"] == "DIVERGENT"


def test_load_returns_accepts_equity_column(tmp_path):
    p = tmp_path / "eq.csv"
    p.write_text("date,nav\n2026-11-01,100\n2026-11-02,110\n2026-11-03,99\n")
    r = cmp.load_returns(str(p))
    assert r == {date(2026, 11, 2): pytest.approx(0.10), date(2026, 11, 3): pytest.approx(-0.10)}


def test_cli_replay_with_compare_writes_outputs(tmp_path, monkeypatch, capsys):
    d0, prices, path = _history(tmp_path)
    monkeypatch.setattr(rp, "ArchiveMarket", lambda offline, log: FakeMarket(prices))
    out = tmp_path / "out"
    first = cli.main(["targets", "replay", path, "--slippage", "none", "--taker-bps", "0", "--out", str(out),
                      "--end", str(d0 + timedelta(days=8))])
    assert first == 0
    eq = (out / "equity.csv").read_text().splitlines()
    theirs = tmp_path / "theirs.csv"
    theirs.write_text("date,equity\n" + "\n".join(eq[1:]) + "\n")
    code = cli.main(["targets", "replay", path, "--slippage", "none", "--taker-bps", "0", "--compare", str(theirs),
                     "--end", str(d0 + timedelta(days=8))])
    text = capsys.readouterr().out
    assert code == 0 and "REPRODUCED" in text
    for name in ("fills.csv", "stops.csv", "funding.csv", "issues.csv", "report.json"):
        assert (out / name).exists()


# --- resume -------------------------------------------------------------------

def _script(seed=7, n=600):
    """A bar-by-bar event stream: random walk prices, target messages with stops, funding."""
    import random

    rnd = random.Random(seed)
    px = {"ETHUSDT": 2000.0, "XYZUSDT": 2.0}
    out = []
    rev = 0
    for i in range(n):
        ts = T0 + i * 60_000
        bar = {}
        for s in px:
            o = px[s]
            c = o * (1 + rnd.gauss(0, 0.004))
            bar[s] = (o, max(o, c) * (1 + abs(rnd.gauss(0, 0.002))), min(o, c) * (1 - abs(rnd.gauss(0, 0.002))))
            px[s] = c
        if i % 480 == 0:
            out.append(("funding", ts, {s: bar[s][0] for s in bar}))
        if i % 97 == 0:
            rev += 1
            e, x = rnd.uniform(-0.5, 0.5), rnd.uniform(-0.05, 0.05)
            side = "sell" if x > 0 else "buy"
            trig = bar["XYZUSDT"][0] * (0.99 if side == "sell" else 1.01)
            stops = [stop(f"lot{rev}", side, round(trig, 6), round(abs(x) / 2, 6))]
            out.append(("targets", ts, (msg(revision=rev, ETHUSDT=round(e, 4), XYZUSDT=(round(x, 4), stops)),
                                        {s: bar[s][0] for s in bar})))
        out.append(("bar", ts, bar))
    return out


def _drive(led, events):
    for kind, ts, data in events:
        if kind == "funding":
            for s, mark in data.items():
                led.apply_funding(s, ts, 0.0001, mark)
        elif kind == "targets":
            led.apply_targets(data[0], ts, data[1])
        else:
            for s, (o, h, low) in data.items():
                led.on_bar(s, ts, o, h, low)


def test_checkpoint_and_restore_at_a_random_bar_is_byte_identical():
    import random

    events = _script()
    whole = Ledger()
    _drive(whole, events)
    assert whole.stop_events and whole.funding  # the script exercises stops and funding
    for cut in random.Random(3).sample(range(1, len(events)), 5):
        first = Ledger()
        _drive(first, events[:cut])
        resumed = Ledger.restore(json.loads(json.dumps(first.checkpoint())))
        _drive(resumed, events[cut:])
        assert json.dumps(resumed.checkpoint()) == json.dumps(whole.checkpoint())


def test_restore_refuses_another_ledger_version():
    state = Ledger().checkpoint()
    state["ledger"] = "ledger-v0"
    with pytest.raises(ValueError):
        Ledger.restore(state)


def test_stop_already_through_its_trigger_is_not_placed():
    led = Ledger(costs=FREE)
    issues = led.apply_targets(msg(ETHUSDT=("0.4", [stop("a", "sell", 2100, 0.1), stop("b", "sell", 1900, 0.1)])),
                               T0, {"ETHUSDT": 2000.0})
    assert [i.code for i in issues] == ["STOP_THROUGH_TRIGGER"]
    assert list(led.live_stops()["ETHUSDT"]) == ["b"]


def test_checkpoint_without_history_keeps_state_and_records_continue():
    events = _script()
    whole = Ledger()
    _drive(whole, events)
    cut = len(events) // 2
    first = Ledger()
    _drive(first, events[:cut])
    state = json.loads(json.dumps(first.checkpoint(history=False)))
    assert state["fills"] == [] and state["stops"] == json.loads(json.dumps(first.checkpoint()))["stops"]
    resumed = Ledger.restore(state)
    _drive(resumed, events[cut:])
    assert first.fills + resumed.fills == whole.fills
    assert first.stop_events + resumed.stop_events == whole.stop_events
    assert first.funding + resumed.funding == whole.funding
    assert resumed.checkpoint(history=False) == whole.checkpoint(history=False)


def test_example_history_loads_with_no_rejected_lines():
    events, rejected = rp.load_events(str(Path(__file__).parent.parent / "examples" / "targets_history.jsonl"), log=lambda s: None)
    assert rejected == [] and len(events) == 7
