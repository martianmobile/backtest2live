"""docs/targets-v1.md stays in step with the contract: its examples pass, and it lists every code."""

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

HAS_CONTRACT = sys.version_info >= (3, 12) and importlib.util.find_spec("trading_engine_interface") is not None
if HAS_CONTRACT:
    HAS_CONTRACT = importlib.util.find_spec("trading_engine_interface.targets") is not None
needs_contract = pytest.mark.skipif(not HAS_CONTRACT, reason="needs trading-engine-interface 0.57+ (targets extra)")

DOC = (Path(__file__).resolve().parent.parent / "docs" / "targets-v1.md").read_text(encoding="utf-8")
EXAMPLES = [json.loads(block) for block in re.findall(r"```json\n(.*?)```", DOC, re.S)]


def test_doc_has_a_message_a_command_and_a_reply():
    assert [sorted(e)[0] for e in EXAMPLES] == ["as_of", "command", "body_sha256"]


@needs_contract
def test_examples_pass_the_contract():
    from trading_engine_interface.targets import TargetReply, check_command, check_message

    message, command, reply = EXAMPLES
    check = check_message(message)
    assert check.ok, check.errors
    assert check_command(command)[1] == []
    TargetReply.model_validate(reply)


@needs_contract
@pytest.mark.parametrize("enum", ["TargetErrorCode", "TargetWarningCode"])
def test_doc_lists_every_code(enum):
    from trading_engine_interface import targets

    for code in getattr(targets, enum):
        assert f"| `{code.value}` |" in DOC, code.value
