"""Compare a replay's daily returns with the strategy owner's own.

The gap is split into what the ledger can name (fees, slippage, funding) and a
residual: fill timing, sizing and rounding, stops, and anything the owner's
simulator does differently. Thresholds (MJ, 2026-12-09; advisory, to revisit
after the first real replay): REPRODUCED when daily correlation >= 0.95 and the
cumulative gap is under 10% of the owner's cumulative return; CLOSE up to 25%;
DIVERGENT beyond.
"""

import csv
import math
from datetime import date, datetime, timezone

REPRODUCED_CORR = 0.95
REPRODUCED_GAP = 0.10
CLOSE_GAP = 0.25
MIN_DAYS = 5

DATE_COLS = ("date", "day", "as_of", "time", "timestamp")
RETURN_COLS = ("return", "ret", "daily_return", "pnl_pct", "r")
EQUITY_COLS = ("equity", "nav", "balance", "value")


def _fail(message):
    raise SystemExit(f"error: {message}")


def _date(text):
    text = str(text).strip()
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        _fail(f"{text!r} is not a date (YYYY-MM-DD)")


def load_returns(path):
    """{date: daily return as a fraction} from a CSV with a date column and a return or equity column."""
    try:
        rows = list(csv.DictReader(open(path, newline="", encoding="utf-8")))
    except OSError as e:
        _fail(f"cannot read {path}: {e.strerror}")
    if not rows:
        _fail(f"{path} has no rows")
    cols = {c.lower().strip(): c for c in rows[0]}
    dcol = next((cols[c] for c in DATE_COLS if c in cols), None)
    rcol = next((cols[c] for c in RETURN_COLS if c in cols), None)
    ecol = next((cols[c] for c in EQUITY_COLS if c in cols), None)
    if dcol is None or (rcol is None and ecol is None):
        _fail(f"{path} needs a date column ({', '.join(DATE_COLS)}) and a return ({', '.join(RETURN_COLS)}) or "
              f"equity ({', '.join(EQUITY_COLS)}) column. Found: {', '.join(rows[0])}")
    try:
        if rcol is not None:
            return {_date(r[dcol]): float(r[rcol]) for r in rows}
        series = sorted((_date(r[dcol]), float(r[ecol])) for r in rows)
    except ValueError as e:
        _fail(f"{path}: {e}")
    return {d: e / p - 1 for (_, p), (d, e) in zip(series, series[1:]) if p}


def returns_from_equity(daily, equity0):
    out, prev = {}, equity0
    for d, eq in daily:
        out[d] = eq / prev - 1 if prev else 0.0
        prev = eq
    return out


def _corr(a, b):
    n = len(a)
    if n < 2:
        return float("nan")
    ma, mb = sum(a) / n, sum(b) / n
    va = sum((x - ma) ** 2 for x in a)
    vb = sum((y - mb) ** 2 for y in b)
    if va == 0 or vb == 0:
        return float("nan")
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / math.sqrt(va * vb)


def _cum(rs):
    out = 1.0
    for r in rs:
        out *= 1 + r
    return out - 1


def _day(ts_ms):
    return datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc).date()


def compare(ours, theirs, ledger, equity0):
    common = sorted(set(ours) & set(theirs))
    if len(common) < MIN_DAYS:
        _fail(f"only {len(common)} days in common between the replay and your returns; need {MIN_DAYS}. "
              f"Replay: {min(ours)}..{max(ours)}; yours: {min(theirs)}..{max(theirs)}")
    a = [ours[d] for d in common]
    b = [theirs[d] for d in common]
    corr = _corr(a, b)
    diffs = [x - y for x, y in zip(a, b)]
    md = sum(diffs) / len(diffs)
    te = math.sqrt(sum((x - md) ** 2 for x in diffs) / max(len(diffs) - 1, 1))
    ours_cum, theirs_cum = _cum(a), _cum(b)
    gap = ours_cum - theirs_cum
    rel = abs(gap) / abs(theirs_cum) if abs(theirs_cum) > 1e-12 else float("inf")

    lags = {}
    for lag in (-1, 1):
        pairs = [(ours[d], theirs[e]) for d in common
                 for e in [date.fromordinal(d.toordinal() + lag)] if e in theirs]
        if len(pairs) >= MIN_DAYS:
            lags[lag] = _corr([p[0] for p in pairs], [p[1] for p in pairs])

    lo, hi = common[0], common[-1]
    fees = sum(f.fee for f in ledger.fills if lo <= _day(f.ts_ms) <= hi) / equity0
    slip = sum(f.slippage for f in ledger.fills if lo <= _day(f.ts_ms) <= hi) / equity0
    funding = sum(e.amount for e in ledger.funding if lo <= _day(e.ts_ms) <= hi) / equity0
    causes = {
        "fees": -fees,
        "slippage": -slip,
        "funding": funding,
        # what the ledger cannot name: fill timing, sizing and rounding, stops, the owner's own model
        "timing_sizing_stops_other": gap + fees + slip - funding,
    }
    largest = max(causes, key=lambda k: abs(causes[k]))

    if not math.isnan(corr) and corr >= REPRODUCED_CORR and rel < REPRODUCED_GAP:
        verdict = "REPRODUCED"
    elif rel <= CLOSE_GAP:
        verdict = "CLOSE"
    else:
        verdict = "DIVERGENT"
    notes = []
    best = max(lags.items(), key=lambda kv: kv[1], default=None)
    if best and not math.isnan(best[1]) and (math.isnan(corr) or best[1] > corr + 0.1):
        notes.append(f"correlation is {best[1]:.2f} with your dates shifted by {best[0]:+d} day; "
                     "check which day your returns are stamped with")
    if abs(theirs_cum) < 0.02:
        notes.append("your cumulative return is under 2%, so the relative gap is sensitive to small differences")
    return {
        "verdict": verdict,
        "days": len(common),
        "from": lo,
        "to": hi,
        "correlation": corr,
        "tracking_error_daily": te,
        "tracking_error_annual": te * math.sqrt(365),
        "yours_cumulative": theirs_cum,
        "replay_cumulative": ours_cum,
        "gap": gap,
        "gap_relative": rel,
        "gap_causes": causes,
        "largest_cause": largest,
        "lag_correlation": lags,
        "notes": notes,
    }


def _pct(x):
    return f"{x * 100:+.2f}%"


def render(result, daily, comparison):
    s = result["replay"]
    lines = [
        f"Replay        {result['messages']} messages, {daily[0][0]} .. {daily[-1][0]} ({len(daily)} days), "
        f"{s['ledger']}, {s['costs']['version']}",
        f"Book          {s['fills']} fills, {s['stop_events']} stop events",
        f"Result        {_pct(s['equity'] / s['equity0'] - 1)} on {s['equity0']:,.0f} USDT; fees "
        f"{_pct(-s['fees'] / s['equity0'])}, slippage {_pct(-s['slippage'] / s['equity0'])}, funding "
        f"{_pct(s['funding'] / s['equity0'])}",
    ]
    no_funding = [n for n in result["notes"] if n.startswith("funding for")]
    if no_funding:
        lines.append(f"WARNING       funding not applied for {len(no_funding)} symbol-month(s); the result and gap "
                     "leave it out (see notes)")
    if result["rejected_lines"]:
        lines.append(f"Rejected      {len(result['rejected_lines'])} lines (see above); they did not trade")
    if result["issues"]:
        lines.append("Warnings      " + ", ".join(f"{k} {v}" for k, v in sorted(result["issues"].items())))
    for n in result["notes"]:
        lines.append(f"Note          {n}")
    if comparison:
        c = comparison
        lines += [
            "",
            f"Compared      {c['days']} days, {c['from']} .. {c['to']}",
            f"Correlation   {c['correlation']:.3f} daily; tracking error {c['tracking_error_annual'] * 100:.1f}% "
            "a year",
            f"Cumulative    yours {_pct(c['yours_cumulative'])}, replay {_pct(c['replay_cumulative'])}, gap "
            f"{_pct(c['gap'])} ({c['gap_relative'] * 100:.0f}% of yours)",
            "Gap by cause  " + ", ".join(f"{k.replace('_', ' ')} {_pct(v)}" for k, v in c["gap_causes"].items()),
        ]
        for n in c["notes"]:
            lines.append(f"Note          {n}")
        lines += ["", f"{c['verdict']}: largest cause is {c['largest_cause'].replace('_', ' ')}."]
    return "\n".join(lines)
