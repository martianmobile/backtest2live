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


def test_revision_trades_only_the_symbols_whose_target_changed():
    led = Ledger()
    led.apply_targets(msg(ETHUSDT="0.5", BTCUSDT="-0.3"), T0, {"ETHUSDT": 2000.0, "BTCUSDT": 40_000.0})
    held, n = led.positions()["ETHUSDT"], len(led.fills)
    moved = {"ETHUSDT": 2400.0, "BTCUSDT": 44_000.0}
    led.apply_targets(msg(revision=2, ETHUSDT="0.50", BTCUSDT="-0.2"), T0 + 60_000, moved)  # 0.50 is 0.5
    assert [f.symbol for f in led.fills[n:]] == ["BTCUSDT"] and led.positions()["ETHUSDT"] == held
    led.apply_targets(msg(revision=3, ETHUSDT=("0.5", [stop("a", "sell", 2300, 0.5)]), BTCUSDT="-0.2"),
                      T0 + 120_000, moved)
    assert len(led.fills) == n + 1 and list(led.live_stops()["ETHUSDT"]) == ["a"]  # stops only: nothing trades
    led.apply_targets(msg(revision=4, BTCUSDT="-0.2"), T0 + 180_000, moved)
    assert [f.symbol for f in led.fills[n + 1:]] == ["ETHUSDT"] and "ETHUSDT" not in led.positions()  # dropped: closed


def test_a_new_day_resizes_every_symbol_even_with_the_same_target():
    led = Ledger(costs=FREE)
    led.apply_targets(msg(ETHUSDT="0.5"), T0, {"ETHUSDT": 2000.0})
    led.apply_targets(msg(as_of="2026-11-02", ETHUSDT="0.5"), T0 + 86_400_000, {"ETHUSDT": 2400.0})
    assert led.positions()["ETHUSDT"] == pytest.approx(0.5 * 110_000 / 2400)


def test_a_unit_change_in_a_revision_resizes_every_symbol():
    led = Ledger(costs=FREE)
    led.apply_targets(msg(ETHUSDT="0.5"), T0, {"ETHUSDT": 2000.0})
    led.apply_targets(msg(revision=2, unit="qty", ETHUSDT="0.5"), T0, {"ETHUSDT": 2000.0})
    assert led.positions()["ETHUSDT"] == pytest.approx(0.5)


def test_revision_does_not_buy_back_what_a_stop_closed():
    led = Ledger(costs=FREE)
    px = {"ETHUSDT": 2000.0, "BTCUSDT": 40_000.0}
    eth = ("0.5", [stop("a", "sell", 1900, 0.5)])
    led.apply_targets(msg(ETHUSDT=eth, BTCUSDT="0.1"), T0, px)
    led.on_bar("ETHUSDT", T0 + 60_000, 1950.0, mark_high=1960.0, mark_low=1890.0)
    assert "ETHUSDT" not in led.positions()
    led.apply_targets(msg(revision=2, ETHUSDT=eth, BTCUSDT="0.2"), T0 + 120_000, px)
    assert set(led.positions()) == {"BTCUSDT"}
    led.apply_targets(msg(as_of="2026-11-02", ETHUSDT="0.5", BTCUSDT="0.2"), T0 + 86_400_000, px)
    assert "ETHUSDT" in led.positions()  # the next day's message states the book afresh


def test_a_symbol_without_a_price_is_tried_again_by_the_next_revision():
    led = Ledger(costs=FREE)
    led.apply_targets(msg(ETHUSDT="0.5", XYZUSDT="0.1"), T0, {"ETHUSDT": 2000.0})
    led.apply_targets(msg(revision=2, ETHUSDT="0.5", XYZUSDT="0.1"), T0 + 60_000, {"ETHUSDT": 2400.0, "XYZUSDT": 2.0})
    assert [f.symbol for f in led.fills] == ["ETHUSDT", "XYZUSDT"]


def test_a_missing_price_does_not_make_the_next_revision_resize_a_held_symbol():
    led = Ledger(costs=FREE)
    led.apply_targets(msg(ETHUSDT="0.5"), T0, {"ETHUSDT": 2000.0})
    led.apply_targets(msg(revision=2, ETHUSDT="0.5"), T0 + 60_000, {})
    led.apply_targets(msg(revision=3, ETHUSDT="0.5"), T0 + 120_000, {"ETHUSDT": 2400.0})
    assert len(led.fills) == 1


@pytest.mark.parametrize("same_day", ["2026-11-01T00:00:00Z", 1793491200, "1793491200", 1793491200000])
def test_the_same_day_written_another_way_is_still_a_revision(same_day):
    contract = pytest.importorskip("trading_engine_interface.targets")
    led = Ledger(costs=FREE)
    led.apply_targets(msg(ETHUSDT="0.5"), T0, {"ETHUSDT": 2000.0})
    again = msg(as_of=same_day, revision=2, ETHUSDT="0.5")
    assert str(contract.check_message(json.dumps(again)).message.as_of) == "2026-11-01"
    led.apply_targets(again, T0 + 60_000, {"ETHUSDT": 2400.0})
    assert len(led.fills) == 1


def test_dropping_a_flat_symbol_cancels_its_stops():
    led = Ledger(costs=FREE)
    led.apply_targets(msg(ETHUSDT=("0", [stop("a", "sell", 1900, 0.5)]), BTCUSDT="0.1"), T0,
                      {"ETHUSDT": 2000.0, "BTCUSDT": 40_000.0})
    led.apply_targets(msg(revision=2, BTCUSDT="0.1"), T0 + 60_000, {"BTCUSDT": 40_000.0})
    assert led.live_stops() == {}


def test_after_a_flatten_the_next_revision_sizes_every_symbol():
    led = Ledger(costs=FREE)
    led.apply_targets(msg(ETHUSDT="0.5"), T0, {"ETHUSDT": 2000.0})
    led.flatten(T0 + 60_000, {"ETHUSDT": 2000.0})
    led.apply_targets(msg(revision=2, ETHUSDT="0.5"), T0 + 120_000, {"ETHUSDT": 2000.0})
    assert led.positions()["ETHUSDT"] == pytest.approx(25.0)


@pytest.mark.parametrize("new", [
    msg(revision=2, ETHUSDT="0.5", BTCUSDT="-0.2", XYZUSDT="0.1"),
    msg(revision=2, ETHUSDT="0.5"),
    msg(revision=2, ETHUSDT=("0.5", [stop("a", "sell", 1500, 0.1)]), BTCUSDT="-0.3"),
    msg(as_of="2026-11-02", ETHUSDT="0.5", BTCUSDT="-0.3"),
])
def test_ledger_trades_exactly_what_the_contract_says(new):
    contract = pytest.importorskip("trading_engine_interface.targets")
    old = msg(ETHUSDT="0.5", BTCUSDT="-0.3")
    led = Ledger()
    led.apply_targets(old, T0, {"ETHUSDT": 2000.0, "BTCUSDT": 40_000.0})
    n = len(led.fills)
    led.apply_targets(new, T0 + 60_000, {"ETHUSDT": 2400.0, "BTCUSDT": 44_000.0, "XYZUSDT": 2.0})
    want = contract.symbols_to_trade(contract.check_message(json.dumps(new)).message,
                                     contract.check_message(json.dumps(old)).message)
    assert sorted(f.symbol for f in led.fills[n:]) == want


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
    prices = {"XYZUSDT": {d0: 2.0}, "ETHUSDT": 2000.0}
    events, _ = rp.load_events(write_jsonl(tmp_path, [msg(XYZUSDT="0.1", ETHUSDT="0.1")]), log=lambda s: None)
    led = Ledger(costs=FREE)
    rp.replay(events, FakeMarket(prices), led, end_day=d0 + timedelta(days=1), log=lambda s: None)
    assert "XYZUSDT" not in led.positions() and led.fills[-1].reason == "settle"
    assert "NO_DATA_SETTLED" in [i.code for i in led.issues]


def test_a_day_with_no_data_for_any_symbol_ends_the_replay_instead_of_settling(tmp_path):
    d0 = date(2026, 11, 1)
    prices = {"XYZUSDT": {d0: 2.0}, "ETHUSDT": {d0: 2000.0}}
    events, _ = rp.load_events(write_jsonl(tmp_path, [msg(XYZUSDT="0.1", ETHUSDT="0.1")]), log=lambda s: None)
    led = Ledger(costs=FREE)
    market = FakeMarket(prices)
    daily = rp.replay(events, market, led, end_day=d0 + timedelta(days=2), log=lambda s: None,
                      today=d0 + timedelta(days=2))
    assert [d for d, _ in daily] == [d0]
    assert set(led.positions()) == {"XYZUSDT", "ETHUSDT"} and "not published" in market.notes[0]


def test_a_day_with_no_data_before_more_messages_is_an_error(tmp_path):
    d0 = date(2026, 11, 1)
    rows = [msg(ETHUSDT="0.1"), msg(as_of="2026-11-03", sent_at="2026-11-03T00:10:00Z", ETHUSDT="0.2")]
    events, _ = rp.load_events(write_jsonl(tmp_path, rows), log=lambda s: None)
    market = FakeMarket({"ETHUSDT": {d0: 2000.0, d0 + timedelta(days=2): 2000.0}})
    with pytest.raises(SystemExit, match="no data"):
        rp.replay(events, market, Ledger(costs=FREE), log=lambda s: None, today=d0 + timedelta(days=3))


def test_a_single_contract_book_whose_data_stops_mid_history_is_settled(tmp_path):
    d0 = date(2026, 11, 1)
    events, _ = rp.load_events(write_jsonl(tmp_path, [msg(XYZUSDT="0.1")]), log=lambda s: None)
    led = Ledger(costs=FREE)
    daily = rp.replay(events, FakeMarket({"XYZUSDT": {d0: 2.0}}), led, end_day=d0 + timedelta(days=2),
                      log=lambda s: None, today=d0 + timedelta(days=30))
    assert len(daily) == 3 and led.positions() == {}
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


def test_resume_on_a_later_day_trades_a_symbol_first_named_while_paused(tmp_path):
    rows = [
        msg(sent_at="2026-11-01T00:10:00Z", ETHUSDT="0.5"),
        {"command": "pause", "command_id": "p", "strategy_id": "s1", "sent_at": "2026-11-01T02:00:00Z"},
        msg(revision=2, sent_at="2026-11-01T03:00:00Z", ETHUSDT="0.5", BTCUSDT="0.1"),
        {"command": "resume", "command_id": "r", "strategy_id": "s1", "sent_at": "2026-11-02T04:00:00Z"},
    ]
    events, _ = rp.load_events(write_jsonl(tmp_path, rows), log=lambda s: None)
    led = Ledger(costs=FREE)
    rp.replay(events, FakeMarket({"ETHUSDT": 2000.0, "BTCUSDT": 40_000.0}), led, end_day=date(2026, 11, 2),
              log=lambda s: None)
    assert [f.symbol for f in led.fills] == ["ETHUSDT", "BTCUSDT"] and led.issues == []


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


# --- venue rules ------------------------------------------------------------------

def test_min_notional_skips_small_opens_and_accumulates_them():
    led = Ledger(costs=FREE, equity0=5_000.0, min_trade_weight=0.0, default_min_notional=5.0)
    issues = led.apply_targets(msg(XYZUSDT="0.0008"), T0, {"XYZUSDT": 2.0})  # 4 USDT
    assert [i.code for i in issues] == ["BELOW_MIN_NOTIONAL"] and led.fills == []
    led.apply_targets(msg(revision=2, XYZUSDT="0.0012"), T0, {"XYZUSDT": 2.0})  # 6 USDT: the whole target trades
    assert led.positions()["XYZUSDT"] == pytest.approx(3.0)


def test_min_notional_lets_reductions_trade_and_closes_a_small_remainder():
    led = Ledger(costs=FREE, equity0=5_000.0, min_trade_weight=0.0, default_min_notional=5.0)
    led.apply_targets(msg(XYZUSDT="0.01"), T0, {"XYZUSDT": 2.0})  # 50 USDT, 25 units
    led.apply_targets(msg(revision=2, XYZUSDT="0.0096"), T0, {"XYZUSDT": 2.0})  # reduce by 2 USDT: allowed
    assert led.positions()["XYZUSDT"] == pytest.approx(24.0)
    led.apply_targets(msg(revision=3, XYZUSDT="0.0006"), T0, {"XYZUSDT": 2.0})  # 3 USDT would remain: close
    assert led.positions() == {}


def test_per_symbol_min_notional_and_step_rounding():
    led = Ledger(costs=FREE, min_trade_weight=0.0, steps={"BTCUSDT": 0.001}, min_notional={"BTCUSDT": 100.0})
    issues = led.apply_targets(msg(BTCUSDT="0.0009", ETHUSDT="0.0009"), T0, {"BTCUSDT": 60_000.0, "ETHUSDT": 2000.0})
    assert [i.code for i in issues] == ["BELOW_MIN_NOTIONAL"]  # BTC 90 USDT under its 100; ETH has no rule
    assert set(led.positions()) == {"ETHUSDT"}
    led.apply_targets(msg(revision=2, BTCUSDT="0.0019"), T0, {"BTCUSDT": 60_000.0})
    assert led.positions()["BTCUSDT"] == pytest.approx(0.003)  # 0.003166 rounded down to the step


def test_equity_drift_resizing_raises_no_issue():
    led = Ledger(costs=FREE)
    led.apply_targets(msg(ETHUSDT="0.5"), T0, {"ETHUSDT": 2000.0})
    led.cash += 1.0  # equity moved a little; the same weight now wants a tiny change
    assert led.apply_targets(msg(revision=2, ETHUSDT="0.5"), T0, {"ETHUSDT": 2000.0}) == []


def test_checkpoint_keeps_venue_rules():
    led = Ledger(steps={"BTCUSDT": 0.001}, min_notional={"BTCUSDT": 100.0}, default_min_notional=5.0)
    back = Ledger.restore(json.loads(json.dumps(led.checkpoint())))
    assert back.steps == led.steps and back.min_notional == led.min_notional and back.default_min_notional == 5.0


def test_load_exchange_info(tmp_path):
    info = {"symbols": [
        {"symbol": "BTCUSDT", "filters": [{"filterType": "LOT_SIZE", "stepSize": "0.001"},
                                          {"filterType": "MARKET_LOT_SIZE", "stepSize": "0.002"},
                                          {"filterType": "MIN_NOTIONAL", "notional": "100"}]},
        {"symbol": "\u725b\u6765USDT", "filters": [{"filterType": "LOT_SIZE", "stepSize": "1"},
                                                    {"filterType": "MIN_NOTIONAL", "notional": "5"}]},
    ]}
    p = tmp_path / "info.json"
    p.write_text(json.dumps(info))
    steps, mins = rp.load_exchange_info(str(p))
    assert steps == {"BTCUSDT": 0.002, "\u725b\u6765USDT": 1.0}
    assert mins == {"BTCUSDT": 100.0, "\u725b\u6765USDT": 5.0}


# --- archive ---------------------------------------------------------------------

def test_archive_url_quotes_non_ascii_symbols(tmp_path, monkeypatch):
    from backtest2live.targets import data

    seen = []

    def fake_urlopen(url, timeout):
        seen.append(url)
        raise data.urllib.error.HTTPError(url, 404, "nf", None, None)

    monkeypatch.setenv("BT2LIVE_CACHE", str(tmp_path))
    monkeypatch.setattr(data.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(Missing):
        data.ArchiveMarket(log=lambda s: None).day("\u725b\u6765USDT", date(2026, 12, 3))
    assert seen[0].isascii() and "%E7%89%9B%E6%9D%A5USDT" in seen[0]


def test_monthly_file_is_split_into_days_on_disk(tmp_path, monkeypatch):
    import io
    import zipfile

    from backtest2live.targets import data

    d1 = day_start_ms(date(2026, 10, 1))
    rows = ["open_time,open,high,low,close,volume,close_time,quote_volume"]
    for day in range(2):
        for m in range(3):
            t = d1 + day * 86_400_000 + m * 60_000
            rows.append(f"{t},{100 + day},{101 + day},{99 + day},{100.5 + day},1,{t + 59_999},{1000 * (m + 1)}")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("x.csv", "\n".join(rows) + "\n")
    body = buf.getvalue()
    import hashlib

    calls = []

    class Resp(io.BytesIO):
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(url, timeout):
        calls.append(url)
        if url.endswith(".CHECKSUM"):
            return Resp(f"{hashlib.sha256(body).hexdigest()}  x.zip".encode())
        return Resp(body)

    monkeypatch.setenv("BT2LIVE_CACHE", str(tmp_path))
    monkeypatch.setattr(data.urllib.request, "urlopen", fake_urlopen)
    market = data.ArchiveMarket(log=lambda s: None)
    b = market.day("ETHUSDT", date(2026, 10, 2))
    assert b.open[0] == 101 and b.mark_close[2] == 101.5 and b.day_quote_volume() == 6000
    n = len(calls)
    assert market.day("ETHUSDT", date(2026, 10, 1)).open[1] == 100
    assert len(calls) == n  # read from the per-day files, no new download
    with pytest.raises(Missing):
        market.day("ETHUSDT", date(2026, 10, 5))


def test_render_warns_when_funding_was_not_applied():
    led = Ledger(costs=FREE)
    result = {"replay": led.summary(), "messages": 1, "rejected_lines": [], "issues": {},
              "notes": ["funding for ETHUSDT 2026-12 is not in the archive; not applied"]}
    text = cmp.render(result, [(date(2026, 12, 1), 100_000.0)], None)
    assert "WARNING       funding not applied for 1 symbol-month" in text


def test_cli_replay_takes_venue_rules(tmp_path, monkeypatch):
    d0, prices, path = _history(tmp_path)
    monkeypatch.setattr(rp, "ArchiveMarket", lambda offline, log: FakeMarket(prices))
    info = tmp_path / "info.json"
    info.write_text(json.dumps({"symbols": [{"symbol": "ETHUSDT", "filters": [
        {"filterType": "LOT_SIZE", "stepSize": "1"}, {"filterType": "MIN_NOTIONAL", "notional": "5"}]}]}))
    out = tmp_path / "o"
    assert cli.main(["targets", "replay", path, "--exchange-info", str(info), "--min-notional", "5", "--equity",
                     "10000", "--out", str(out), "--end", str(d0 + timedelta(days=8))]) == 0
    report = json.loads((out / "report.json").read_text())
    assert report["replay"]["venue_rules"] == {"steps": 1, "min_notional": 1, "default_min_notional": 5.0}
    qtys = [float(r.split(",")[2]) for r in (out / "fills.csv").read_text().splitlines()[1:]]
    assert all(q == int(q) for q in qtys)  # rounded to the 1-unit step
