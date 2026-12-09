"""backtest2live · targets — check a target-position message before you send it.

    bt2live targets validate targets.json
    bt2live targets validate targets.json --previous yesterday.json --max-gross 5

A strategy that runs on its own server sends Martian Mobile's paper ledger the
book it wants to hold: a full snapshot of signed targets per symbol, with
reduce-only stops per lot (the `targets/v1` contract in `trading-engine-interface`).
`validate` runs the same checks the receiver runs, with the same codes and field
paths, so a message that passes here is not rejected for its shape or its limits.

Checked here: the schema, position_count, duplicate symbols and stop ids, gross
against your limit, stops that add up to more than their target, stop caps, and,
with --previous, the revision rules and which symbols a revision would trade.
Not checked here, because they need live venue data or the book: symbol status,
exclusions, minimum trade sizes and fired stops. The receiver returns those as
warnings.

Runs on your machine and sends nothing. Needs Python 3.12 and the targets extra:
pip install 'backtest2live[targets]'.

Exit code: 0 passes (warnings allowed), 1 would be rejected, 3 error.
"""

import importlib
import json
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

EXTRA_HINT = (
    "bt2live targets needs Python 3.12+ and trading-engine-interface 0.57 or later: "
    "pip install 'backtest2live[targets]'"
)


def add_arguments(p):
    sub = p.add_subparsers(dest="targets_command", metavar="<action>", parser_class=type(p))
    sub.required = True
    v = sub.add_parser(
        "validate",
        help="Check a target message against the targets/v1 contract, offline",
        description="Run the receiver's checks on a target message. Exit code: 0 passes, 1 would be rejected, "
                    "3 error.",
    )
    v.add_argument("message", help="The target message, a JSON file")
    v.add_argument("--previous", metavar="PATH",
                   help="The last message accepted for this strategy. Adds the revision rules and lists the "
                        "symbols this message would trade")
    v.add_argument("--strategy-id", help="The strategy id your key is issued for")
    v.add_argument("--max-gross", help="Your agreed limit on the sum of |target| in weight mode (default: 5)")
    v.add_argument("--min-trade-weight",
                   help="Your agreed minimum change, as a share of equity (default: 0.0005). Reported only")
    v.add_argument("--max-stops-per-symbol", type=int, help="Default: 50")
    v.add_argument("--max-stops-per-message", type=int, help="Default: 2000")
    v.add_argument("--max-revisions-per-day", type=int, help="Default: 24")
    v.add_argument("--json", action="store_true", help="Print the result as JSON")
    v.set_defaults(run=run_validate)


def _fail(message):
    raise SystemExit(f"error: {message}")


def _contract():
    if sys.version_info < (3, 12):
        _fail(EXTRA_HINT)
    try:
        return importlib.import_module("trading_engine_interface.targets")
    except ImportError:
        _fail(EXTRA_HINT)


def _read(path):
    try:
        return Path(path).read_bytes()
    except OSError as e:
        _fail(f"cannot read {path}: {e.strerror}")


def _decimal(text, flag):
    try:
        return Decimal(text)
    except InvalidOperation:
        _fail(f"{flag} {text!r} is not a number")


def _limits(contract, args):
    given = {
        "max_gross": None if args.max_gross is None else _decimal(args.max_gross, "--max-gross"),
        "min_trade_weight": None if args.min_trade_weight is None else _decimal(args.min_trade_weight,
                                                                                "--min-trade-weight"),
        "max_stops_per_symbol": args.max_stops_per_symbol,
        "max_stops_per_message": args.max_stops_per_message,
        "max_revisions_per_day": args.max_revisions_per_day,
    }
    try:
        return contract.TargetLimits(**{k: v for k, v in given.items() if v is not None})
    except ValueError as e:
        _fail(f"bad limit: {e}")


def _issue_line(issue):
    where = f" at {issue.path}" if issue.path else ""
    return f"  {issue.code}{where}: {issue.detail}"


def run_validate(args):
    contract = _contract()
    limits = _limits(contract, args)
    previous = None
    if args.previous:
        prev_check = contract.check_message(_read(args.previous))
        if prev_check.message is None:
            _fail(f"--previous {args.previous} is not a valid target message: "
                  + "; ".join(f"{i.path or 'message'}: {i.detail}" for i in prev_check.errors))
        previous = prev_check.message

    result = contract.check_message(_read(args.message), limits=limits, previous=previous,
                                    expected_strategy_id=args.strategy_id)
    trades = None
    if result.message is not None and previous is not None:
        trades = contract.symbols_to_trade(result.message, previous)

    if args.json:
        print(json.dumps({
            "verdict": "PASS" if result.ok else "REJECT",
            "errors": [i.model_dump() for i in result.errors],
            "warnings": [i.model_dump() for i in result.warnings],
            "symbols_to_trade": trades,
        }, indent=2))
        return 0 if result.ok else 1

    msg = result.message
    if msg is not None:
        n_stops = sum(len(p.stops) for p in msg.positions)
        print(f"Message       {msg.strategy_id} {msg.as_of} revision {msg.revision}, config {msg.config_version}")
        print(f"Book          {len(msg.positions)} symbols, {n_stops} stops, unit {msg.unit}")
        if msg.unit == "weight":
            gross = sum((abs(p.target) for p in msg.positions), Decimal(0))
            net = sum((p.target for p in msg.positions), Decimal(0))
            print(f"Exposure      gross {gross}, net {net} (limit {limits.max_gross})")
    if trades is not None:
        shown = ", ".join(trades[:12]) + (f" and {len(trades) - 12} more" if len(trades) > 12 else "")
        print(f"Would trade   {len(trades)} symbols" + (f": {shown}" if trades else " (stops only)"))
    if result.errors:
        print(f"\nREJECT: {len(result.errors)} error(s). The receiver would change nothing.")
        for issue in result.errors:
            print(_issue_line(issue))
    else:
        print("\nPASS: the receiver would accept this message's shape and limits.")
    if result.warnings:
        print(f"\n{len(result.warnings)} warning(s): these stops or symbols are skipped, the rest trades.")
        for issue in result.warnings:
            print(_issue_line(issue))
    return 0 if result.ok else 1
