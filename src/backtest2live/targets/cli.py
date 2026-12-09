"""`bt2live targets` subcommands."""

import json
import os
import sys

from backtest2live.targets import replay, validate
from backtest2live.targets.client import TargetsClient, TargetsError, TargetsRejected

URL_ENV = "MM_TARGETS_URL"
KEY_ENV = "MM_TARGETS_KEY"
STRATEGY_ENV = "MM_TARGETS_STRATEGY"


def add_arguments(p):
    sub = p.add_subparsers(dest="targets_command", metavar="<action>", parser_class=type(p))
    sub.required = True
    validate.add_arguments(sub)
    replay.add_arguments(sub)

    sc = sub.add_parser("schema", help="Print the targets/v1 JSON Schemas, for senders in other languages",
                        description="Print the JSON Schemas of the target message, book command and reply. "
                                    "Needs Python 3.12+ and the targets extra.")
    sc.set_defaults(run=run_schema)

    s = sub.add_parser("send", help="Send a target message (checks it first)",
                       description="POST a targets/v1 message. Runs the receiver's checks first and sends nothing "
                                   "if they fail. Exit code: 0 accepted, 1 rejected, 3 error.")
    s.add_argument("message", help="The target message, a JSON file")
    _connection(s)
    s.add_argument("--no-check", action="store_true", help="Skip the local checks (the receiver still runs them)")
    s.set_defaults(run=run_send)

    c = sub.add_parser("command", help="Send a book command: flatten, pause or resume",
                       description="POST a book command. Exit code: 0 accepted, 1 rejected, 3 error.")
    c.add_argument("action", choices=("flatten", "pause", "resume"))
    c.add_argument("--command-id", help="Reuse an id to resend the same command (default: a new UUID)")
    _connection(c)
    c.set_defaults(run=run_command)

    for leaf, text in (("state", "Positions, live stops and stops fired since your last message"),
                       ("record", "Your messages, fills, stop events, funding and daily equity")):
        g = sub.add_parser(leaf, help=text, description=text + ". Prints JSON.")
        _connection(g)
        g.set_defaults(run=run_get, leaf=leaf)


def _connection(p):
    p.add_argument("--url", help=f"API base URL (default: ${URL_ENV})")
    p.add_argument("--strategy-id", help=f"Your strategy id (default: ${STRATEGY_ENV})")
    p.add_argument("--key-env", default=KEY_ENV, help=f"Environment variable holding your key (default: {KEY_ENV})")


def _client(args, check=True):
    url = args.url or os.environ.get(URL_ENV)
    sid = args.strategy_id or os.environ.get(STRATEGY_ENV)
    key = os.environ.get(args.key_env)
    missing = [what for what, v in (("--url or $" + URL_ENV, url), ("--strategy-id or $" + STRATEGY_ENV, sid),
                                    ("$" + args.key_env, key)) if not v]
    if missing:
        raise SystemExit(f"error: set {', '.join(missing)}")
    try:
        return TargetsClient(url, key, sid, check=check)
    except ValueError as e:
        raise SystemExit(f"error: {e}")


def _dump(reply):
    data = reply.model_dump(mode="json") if hasattr(reply, "model_dump") else reply
    print(json.dumps(data, indent=2, default=str))
    return data


def _status(data):
    return 0 if isinstance(data, dict) and data.get("status") == "accepted" else 1


def run_send(args):
    client = _client(args, check=not args.no_check)
    try:
        body = open(args.message, "rb").read()
    except OSError as e:
        raise SystemExit(f"error: cannot read {args.message}: {e.strerror}")
    try:
        return _status(_dump(client.send(body)))
    except TargetsRejected as e:
        print(f"REJECT (not sent): {len(e.issues)} error(s)", file=sys.stderr)
        for i in e.issues:
            print(f"  {i.code} at {i.path or 'message'}: {i.detail}", file=sys.stderr)
        return 1
    except TargetsError as e:
        raise SystemExit(f"error: {e}")


def run_command(args):
    client = _client(args, check=False)
    try:
        return _status(_dump(client.command(args.action, command_id=args.command_id)))
    except TargetsError as e:
        raise SystemExit(f"error: {e}")


def run_get(args):
    client = _client(args, check=False)
    try:
        _dump(getattr(client, args.leaf)())
    except TargetsError as e:
        raise SystemExit(f"error: {e}")
    return 0


def run_schema(args):
    contract = validate._contract()
    print(json.dumps(contract.json_schemas(), indent=2))
    return 0
