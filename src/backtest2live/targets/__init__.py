"""backtest2live · targets — the targets/v1 contract for a strategy that runs on its own server.

    bt2live targets validate today.json            check a message offline
    bt2live targets replay messages.jsonl          price a history with the paper ledger
    bt2live targets send today.json                send it (TargetsClient underneath)
    bt2live targets state | record | command flatten

The paper ledger is `backtest2live.targets.ledger`; the paper service runs the
same module at a pinned version, so a paper record can be recomputed here.
"""

from backtest2live.targets.client import TargetsClient, TargetsError, TargetsRejected
from backtest2live.targets.ledger import CostModel, Ledger

__all__ = ["TargetsClient", "TargetsError", "TargetsRejected", "Ledger", "CostModel", "add_arguments"]


def add_arguments(p):
    from backtest2live.targets import cli

    cli.add_arguments(p)
