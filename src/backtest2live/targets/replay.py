"""`bt2live targets replay`: price a target-message history with the paper ledger.

    bt2live targets replay messages.jsonl
    bt2live targets replay messages.jsonl --compare my_daily_returns.csv --out replay/

Input is JSON Lines, one `targets/v1` message per line in the order they were
sent (book commands `{"command": "flatten", ...}` may be mixed in). Each message
trades at the open of the first 1-minute bar that starts after its `sent_at`;
on paper the receipt time takes that place. Data comes from the Binance USD-M
public archive, downloaded on your machine.

With --compare, the replay's daily returns are set against yours:
REPRODUCED (correlation >= 0.95 and a cumulative gap under 10% of your
cumulative return), CLOSE (gap up to 25%) or DIVERGENT. Advisory: the verdict
says whether the mechanics line up, not whether the strategy is good.

Exit code: 0 REPRODUCED or no comparison, 1 CLOSE, 2 DIVERGENT, 3 error.
"""

import csv
import importlib
import json
import os
import sys
from datetime import date, datetime, timedelta, timezone

from backtest2live.targets import compare as cmp
from backtest2live.targets.data import DAY_MS, MINUTE_MS, ArchiveMarket, Missing, day_start_ms, days
from backtest2live.targets.ledger import CostModel, Ledger

EXIT = {"REPRODUCED": 0, "CLOSE": 1, "DIVERGENT": 2}


def _fail(message):
    raise SystemExit(f"error: {message}")


def parse_time(text):
    t = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return int(t.timestamp() * 1000)


def fill_bar(ts_ms):
    """Open of the first 1-minute bar that starts after ts_ms (00:12:30 -> 00:13:00, 00:10:00 -> 00:11:00)."""
    return (ts_ms // MINUTE_MS + 1) * MINUTE_MS


def _contract():
    if sys.version_info < (3, 12):
        return None
    try:
        return importlib.import_module("trading_engine_interface.targets")
    except ImportError:
        return None


def load_events(path, log=print):
    """Messages and commands from a JSON Lines file, checked with the contract when it is installed.

    Returns (events, rejected): events are (fill_ts_ms, kind, body) in send order;
    rejected are (line, reasons) for lines the receiver would refuse.
    """
    contract = _contract()
    if contract is None:
        log("note: messages are not checked against targets/v1 (needs Python 3.12+ and the targets extra); "
            "run `bt2live targets validate` on them, or install 'backtest2live[targets]'")
    try:
        lines = open(path, encoding="utf-8").read().splitlines()
    except OSError as e:
        _fail(f"cannot read {path}: {e.strerror}")
    events, rejected = [], []
    previous = None
    seen = {}
    for n, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            body = json.loads(line)
        except ValueError as e:
            rejected.append((n, [f"not JSON: {e}"]))
            continue
        if not isinstance(body, dict):
            rejected.append((n, ["not a JSON object"]))
            continue
        try:
            ts = fill_bar(parse_time(body["sent_at"]))
        except (KeyError, ValueError) as e:
            rejected.append((n, [f"sent_at missing or not a time: {e}"]))
            continue
        if "command" in body:
            if body["command"] not in ("flatten", "pause", "resume"):
                rejected.append((n, [f"unknown command {body['command']!r}"]))
                continue
            events.append((ts, "command", body))
            continue
        key = (body.get("as_of"), body.get("revision"))
        if key in seen:
            if seen[key] != body:
                rejected.append((n, ["REVISION_CONFLICT: same as_of and revision with a different body"]))
            continue  # an identical resend trades once
        if contract is not None:
            check = contract.check_message(line, previous=previous)
            if not check.ok:
                rejected.append((n, [f"{i.code} at {i.path or 'message'}: {i.detail}" for i in check.errors]))
                continue
            previous = check.message
        else:
            missing = [k for k in ("as_of", "revision", "positions") if k not in body]
            if missing:
                rejected.append((n, [f"missing {', '.join(missing)}"]))
                continue
        seen[key] = body
        events.append((ts, "targets", body))
    events.sort(key=lambda e: e[0])  # stable: same-bar events keep file order
    return events, rejected


def _symbols(body):
    return {p["symbol"] for p in body.get("positions", [])}


UNPUBLISHED_DAYS = 2  # the archive publishes a day after it ends, sometimes hours late


def replay(events, market, ledger, end_day=None, log=print, today=None):
    """Drive the ledger over the archive bars. Returns daily rows [(date, equity)]."""
    if not events:
        _fail("no messages to replay")
    first = datetime.fromtimestamp(events[0][0] / 1000, tz=timezone.utc).date()
    last_event = datetime.fromtimestamp(events[-1][0] / 1000, tz=timezone.utc).date()
    end_day = end_day or last_event + timedelta(days=1)
    if end_day < last_event:
        _fail(f"--end {end_day} is before the last message ({last_event})")

    today = today or datetime.now(timezone.utc).date()
    recent = today - timedelta(days=UNPUBLISHED_DAYS)
    queue = list(events)
    paused, latest = False, None
    daily = []
    volume_known = set()
    funding_cache = {}

    def funding_for(sym, day):
        key = (sym, day.year, day.month)
        if key not in funding_cache:
            by_minute = {}
            for ts, rate in market.funding(sym, (day.year, day.month)):
                by_minute[ts] = rate
            funding_cache[key] = by_minute
        return funding_cache[key]

    for day in days(first, end_day):
        start = day_start_ms(day)
        todays = [e for e in queue if e[0] < start + DAY_MS]
        queue = queue[len(todays):]
        needed = set(s for s, q in ledger.qty.items() if q != 0) | set(ledger.live_stops())
        for _, kind, body in todays:
            if kind == "targets":
                needed |= _symbols(body)
            elif body["command"] == "resume" and latest is not None:
                needed |= _symbols(latest)  # sent while paused on an earlier day
        bars, missing = {}, []
        for sym in sorted(needed):
            try:
                bars[sym] = market.day(sym, day)
            except Missing:
                missing.append(sym)
        if missing and not bars and day >= recent:
            # No symbol has data on a recent day: the archive has not published it yet, not a mass delisting.
            if queue or todays:
                _fail(f"the archive has no data for {day} for any of {len(missing)} symbols, and messages follow it")
            market.notes.append(f"the archive has no data for {day} yet (not published); the replay ends on "
                                f"{day - timedelta(days=1)}")
            break
        for sym in missing:
            held = ledger.qty.get(sym, 0.0)
            if held:
                px = ledger.last_mark.get(sym)
                if px is None:
                    ledger.issue(start, "NO_DATA", sym, f"no archive data on {day} and no earlier mark; kept")
                    continue
                ledger.settle(sym, start, px, "settle")
                ledger.issue(start, "NO_DATA_SETTLED", sym,
                             f"no archive data on {day}; closed at the last mark {px} (delisted?)")
        for sym in bars:
            if sym not in volume_known:
                try:
                    ledger.set_liquidity(sym, market.day(sym, day - timedelta(days=1)).day_quote_volume())
                except Missing:
                    ledger.set_liquidity(sym, None)
                volume_known.add(sym)
        funding = {}
        for sym in bars:
            for ts, rate in funding_for(sym, day).items():
                if start <= ts < start + DAY_MS:
                    funding.setdefault((ts - start) // MINUTE_MS, []).append((sym, rate))

        ei = 0
        for m in range(1440):
            ts = start + m * MINUTE_MS
            for sym, rate in funding.get(m, ()):
                b = bars[sym]
                mark = b.mark_open[m] if b.mark_open[m] is not None else ledger.last_mark.get(sym)
                if mark is not None:
                    ledger.apply_funding(sym, ts, rate, mark)
            while ei < len(todays) and todays[ei][0] <= ts:
                _, kind, body = todays[ei]
                ei += 1
                prices = {s: b.open[m] for s, b in bars.items() if b.open[m] is not None}
                marks = {s: b.mark_open[m] for s, b in bars.items() if b.mark_open[m] is not None}
                if kind == "command":
                    if body["command"] == "flatten":
                        ledger.mark(marks)
                        ledger.flatten(ts, prices)
                    elif body["command"] == "pause":
                        paused = True
                    elif body["command"] == "resume":
                        paused = False
                        if latest is not None:
                            ledger.apply_targets(latest, ts, prices, marks)
                    continue
                latest = body
                if not paused:
                    ledger.apply_targets(body, ts, prices, marks)
            for sym, live in list(ledger.stops.items()):
                b = bars.get(sym)
                if live and b is not None and b.open[m] is not None and b.mark_high[m] is not None:
                    ledger.on_bar(sym, ts, b.open[m], b.mark_high[m], b.mark_low[m])
        ledger.mark({s: b.last_mark() for s, b in bars.items()})
        daily.append((day, ledger.equity()))
    return daily


def _write_csv(path, rows, header):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)


def _iso(ts_ms):
    return datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def write_outputs(out, ledger, daily, result):
    os.makedirs(out, exist_ok=True)
    _write_csv(os.path.join(out, "fills.csv"),
               [(_iso(f.ts_ms), f.symbol, f"{f.qty:.10g}", f"{f.ref_price:.10g}", f"{f.price:.10g}", f"{f.fee:.6f}",
                 f"{f.slippage:.6f}", f.reason, f.message, f.stop_id) for f in ledger.fills],
               ["time", "symbol", "qty", "ref_price", "price", "fee", "slippage", "reason", "message", "stop_id"])
    _write_csv(os.path.join(out, "stops.csv"),
               [(_iso(e.ts_ms), e.symbol, e.stop_id, e.side, e.trigger_price, f"{e.qty:.10g}", f"{e.price:.10g}",
                 e.note) for e in ledger.stop_events],
               ["time", "symbol", "stop_id", "side", "trigger_price", "qty", "price", "note"])
    _write_csv(os.path.join(out, "funding.csv"),
               [(_iso(e.ts_ms), e.symbol, e.rate, e.mark, f"{e.position:.10g}", f"{e.amount:.6f}")
                for e in ledger.funding],
               ["time", "symbol", "rate", "mark", "position", "amount"])
    _write_csv(os.path.join(out, "equity.csv"), [(d.isoformat(), f"{eq:.4f}") for d, eq in daily],
               ["date", "equity"])
    _write_csv(os.path.join(out, "issues.csv"),
               [(_iso(i.ts_ms), i.code, i.symbol, i.message, i.detail) for i in ledger.issues],
               ["time", "code", "symbol", "message", "detail"])
    with open(os.path.join(out, "report.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2, default=str, ensure_ascii=False)


def load_exchange_info(path):
    """Quantity step (MARKET_LOT_SIZE, else LOT_SIZE) and minimum notional per symbol from Binance exchangeInfo."""
    try:
        data = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError) as e:
        _fail(f"cannot read --exchange-info {path}: {e}")
    steps, min_notional = {}, {}
    for sym in data.get("symbols", []):
        filters = {f.get("filterType"): f for f in sym.get("filters", [])}
        lot = filters.get("MARKET_LOT_SIZE") or filters.get("LOT_SIZE") or {}
        try:
            if float(lot.get("stepSize", 0)) > 0:
                steps[sym["symbol"]] = float(lot["stepSize"])
            notional = filters.get("MIN_NOTIONAL", {}).get("notional")
            if notional is not None and float(notional) > 0:
                min_notional[sym["symbol"]] = float(notional)
        except (KeyError, TypeError, ValueError) as e:
            _fail(f"--exchange-info {path}: unreadable filters for {sym.get('symbol')}: {e}")
    if not steps:
        _fail(f"--exchange-info {path} lists no contracts with a LOT_SIZE filter")
    return steps, min_notional


def add_arguments(sub):
    r = sub.add_parser(
        "replay",
        help="Price a target-message history with the paper ledger on Binance public data",
        description="Replay targets/v1 messages (JSON Lines) through the paper ledger on the Binance USD-M public "
                    "archive, and compare with your own daily returns. Exit code: 0 REPRODUCED or no comparison, "
                    "1 CLOSE, 2 DIVERGENT, 3 error.",
    )
    r.add_argument("messages", help="JSON Lines file, one targets/v1 message (or book command) per line")
    r.add_argument("--compare", metavar="CSV",
                   help="Your daily results: a date column and a return column (or an equity column)")
    r.add_argument("--out", metavar="DIR", help="Write fills, stops, funding, equity, issues and report.json here")
    r.add_argument("--end", help="Last UTC day to replay (default: the day after the last message)")
    r.add_argument("--equity", type=float, default=100_000.0, help="Starting paper equity in USDT (default: 100000)")
    r.add_argument("--taker-bps", type=float, default=5.0, help="Taker fee in bps (default: 5)")
    r.add_argument("--slippage", choices=("buckets", "none"), default="buckets",
                   help="buckets: half-spread by liquidity plus square-root impact (default); none: no slippage")
    r.add_argument("--min-trade-weight", type=float, default=0.0005,
                   help="Smaller changes are skipped, closes always trade (default: 0.0005)")
    r.add_argument("--exchange-info", metavar="JSON",
                   help="Binance USD-M exchangeInfo (GET https://fapi.binance.com/fapi/v1/exchangeInfo, saved to a "
                        "file): rounds quantities to each contract's step and applies its minimum notional")
    r.add_argument("--min-notional", type=float, default=0.0,
                   help="Minimum order notional in USDT for contracts not in --exchange-info (default: 0, off)")
    r.add_argument("--offline", action="store_true", help="Use cached archive files only")
    r.add_argument("--json", action="store_true", help="Print the result as JSON")
    r.set_defaults(run=run_replay)


def run_replay(args):
    log = (lambda s: print(s, file=sys.stderr)) if args.json else print
    events, rejected = load_events(args.messages, log=log)
    for line, reasons in rejected:
        log(f"line {line} rejected: {'; '.join(reasons)}")
    costs = CostModel(taker_bps=args.taker_bps)
    if args.slippage == "none":
        costs = CostModel(taker_bps=args.taker_bps, buckets=((0.0, 0.0),), impact_coef=0.0)
    steps, min_notional = load_exchange_info(args.exchange_info) if args.exchange_info else ({}, {})
    ledger = Ledger(equity0=args.equity, costs=costs, min_trade_weight=args.min_trade_weight, steps=steps,
                    min_notional=min_notional, default_min_notional=args.min_notional)
    market = ArchiveMarket(offline=args.offline, log=log)
    end = None
    if args.end:
        try:
            end = date.fromisoformat(args.end)
        except ValueError:
            _fail(f"--end {args.end!r} is not a date (YYYY-MM-DD)")
    if events:
        last = datetime.fromtimestamp(events[-1][0] / 1000, tz=timezone.utc).date()
        end = end or last + timedelta(days=1)
        yesterday = datetime.now(timezone.utc).date() - timedelta(days=1)
        if end > yesterday:
            log(f"note: the archive publishes each day after it ends; the replay stops at {yesterday}")
            end = max(yesterday, last)
    daily = replay(events, market, ledger, end_day=end, log=log)

    result = {"replay": ledger.summary(), "messages": sum(1 for e in events if e[1] == "targets"),
              "rejected_lines": [{"line": n, "reasons": r} for n, r in rejected],
              "issues": {}, "notes": list(market.notes)}
    for i in ledger.issues:
        result["issues"][i.code] = result["issues"].get(i.code, 0) + 1
    ours = cmp.returns_from_equity(daily, args.equity)
    comparison = None
    if args.compare:
        comparison = cmp.compare(ours, cmp.load_returns(args.compare), ledger, args.equity)
        result["comparison"] = comparison
    if args.out:
        write_outputs(args.out, ledger, daily, result)

    if args.json:
        print(json.dumps(result, indent=2, default=str))
    else:
        print(cmp.render(result, daily, comparison))
    return EXIT[comparison["verdict"]] if comparison else 0
