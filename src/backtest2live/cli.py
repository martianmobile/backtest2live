"""`bt2live` command line.

Exit codes: 0/1/2 carry the verdict of the evaluator that ran (see each
subcommand's help); 3 means the run failed (bad input or usage), so a failed
run never reads as a verdict in CI.
"""

import argparse
import sys

from backtest2live import __version__, convergence, costgap, fillgap, importers, mcp, preflight, tearsheet
from backtest2live import register
from backtest2live import run as runner
from backtest2live import targets

EXIT_ERROR = 3


class _Parser(argparse.ArgumentParser):
    # argparse exits 2 on a usage error, which would read as KILL.
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(EXIT_ERROR, f"{self.prog}: error: {message}\n")


def build_parser():
    p = _Parser(
        prog="bt2live",
        description="Check a backtest against what live execution would do.",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="command", metavar="<command>", parser_class=_Parser)
    sub.required = True

    c = sub.add_parser(
        "convergence",
        help="Variant-sweep convergence: CONVERGED / ITERATE / KILL",
        description="Convergence analysis for variant backtest sweeps. "
                    "Exit code: 0 CONVERGED, 1 ITERATE, 2 KILL, 3 error.",
    )
    convergence.add_arguments(c)
    c.set_defaults(run=convergence.run)

    f = sub.add_parser(
        "fill-gap",
        help="Your backtest's passive fills vs a queue proxy on market data",
        description="Re-run your backtest's resting orders under a queue proxy on top-of-book and trades. "
                    "Exit code: 0 CONSISTENT, 1 OVERSTATED, 3 error.",
    )
    fillgap.add_arguments(f)
    f.set_defaults(run=fillgap.run)

    g = sub.add_parser(
        "cost-gap",
        help="Your backtest's taker orders re-priced on the real book",
        description="Re-price market orders and marketable limits against top-of-book at arrival, with latency. "
                    "Exit code: 0 CONSISTENT or REPORTED, 1 OVERSTATED, 3 error.",
    )
    costgap.add_arguments(g)
    g.set_defaults(run=costgap.run)

    i = sub.add_parser(
        "import",
        help="Convert an engine's export (Nautilus, LEAN, backtrader, vectorbt, freqtrade, Hummingbot) "
             "into the order-log schema",
        description="Write a backtest engine's native order or trade export as the order log fill-gap and "
                    "cost-gap read. Exit code: 0 written, 3 error.",
    )
    importers.add_arguments(i)
    i.set_defaults(run=importers.run)

    m = sub.add_parser(
        "mcp",
        help="Serve the checks to an AI assistant over MCP (stdio)",
        description="Model Context Protocol server on stdin/stdout: tools convergence, fill_gap, cost_gap. "
                    "Start it from an MCP client's config; it runs until stdin closes.",
    )
    mcp.add_arguments(m)
    m.set_defaults(run=mcp.run)

    t = sub.add_parser(
        "tearsheet",
        help="One shareable performance sheet, labelled backtest or self-reported live",
        description="Performance sheet from an equity curve or an order log with P&L, with its provenance in "
                    "the header. Markdown on stdout; --out writes HTML and JSON. Exit code: 0 written, 3 error.",
    )
    tearsheet.add_arguments(t)
    t.set_defaults(run=tearsheet.run)

    pf = sub.add_parser(
        "preflight",
        help="Every available check in one report: out-of-sample, execution realism, capacity, risk",
        description="Run convergence, fill-gap and cost-gap on what you pass and write one report, each "
                    "section pass / warn / fail / not run. Exit code: 0 pass, 1 warn, 2 fail, 3 error or no check ran.",
    )
    preflight.add_arguments(pf)
    pf.set_defaults(run=preflight.run)

    r = sub.add_parser(
        "run",
        help="Backtest a strategy written against trading-engine-interface, locally",
        description="Replay public candles through your strategy's decide() and report the result. Fills are "
                    "the optimistic end of the band. Needs Python 3.12+ and the run extra. "
                    "Exit code: 0 ran, 3 error.",
    )
    runner.add_arguments(r)
    r.set_defaults(run=runner.run)

    rg = sub.add_parser(
        "register",
        help="Send the strategy you backtested with `run` to the hosted paper worker",
        description="Load your package here, pack its source into one zip, upload it with your key and print the "
                    "worker's load check. --dry-run builds and sends nothing; --status shows what is registered. "
                    "Needs Python 3.12+ and the run extra. Exit code: 0 registered (or loaded, with --status), "
                    "1 with --status when nothing is loaded, 3 error or a failed load check.",
    )
    register.add_arguments(rg)
    rg.set_defaults(run=register.run)

    tg = sub.add_parser(
        "targets",
        help="Target-position messages for a strategy that runs on its own server: check, replay, send",
        description="Tools for the targets/v1 contract: validate, replay, send. validate and the local checks in send "
                    "need Python 3.12+ and the targets extra; replay runs anywhere.",
    )
    targets.add_arguments(tg)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.run(args)
    except SystemExit as e:
        # Evaluators raise SystemExit("error: ...") on bad input.
        if isinstance(e.code, str):
            print(e.code, file=sys.stderr)
            return EXIT_ERROR
        raise
    except Exception as e:  # a crash must not read as a verdict
        print(f"error: {type(e).__name__}: {e}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
