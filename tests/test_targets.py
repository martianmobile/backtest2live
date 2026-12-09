"""`bt2live targets validate`. The contract tests need Python 3.12+ and trading-engine-interface 0.57+."""

import copy
import importlib.util
import json
import sys

import pytest

from backtest2live import cli

HAS_CONTRACT = sys.version_info >= (3, 12) and importlib.util.find_spec("trading_engine_interface") is not None
if HAS_CONTRACT:
    HAS_CONTRACT = importlib.util.find_spec("trading_engine_interface.targets") is not None
needs_contract = pytest.mark.skipif(not HAS_CONTRACT, reason="needs trading-engine-interface 0.57+ (targets extra)")

MESSAGE = {
    "schema": "targets/v1",
    "strategy_id": "team-a-01",
    "venue": "binance-usdm",
    "as_of": "2026-12-08",
    "revision": 1,
    "sent_at": "2026-12-08T00:12:30Z",
    "config_version": "cfg-1",
    "unit": "weight",
    "position_count": 2,
    "positions": [
        {"symbol": "ETHUSDT", "target": "0.040"},
        {"symbol": "XYZUSDT", "target": "-0.012",
         "stops": [{"stop_id": "c1207-XYZ", "side": "buy", "size": "0.007", "trigger_price": "1.84"},
                   {"stop_id": "c1205-XYZ", "side": "buy", "size": "0.005", "trigger_price": "2.10"}]},
    ],
}


def write(tmp_path, name, body):
    path = tmp_path / name
    path.write_text(json.dumps(body))
    return str(path)


def test_parser_accepts_validate():
    args = cli.build_parser().parse_args(["targets", "validate", "m.json", "--previous", "p.json", "--json"])
    assert args.message == "m.json" and args.previous == "p.json" and args.json


def test_targets_needs_an_action():
    with pytest.raises(SystemExit) as e:
        cli.build_parser().parse_args(["targets"])
    assert e.value.code == cli.EXIT_ERROR


@pytest.mark.skipif(HAS_CONTRACT, reason="checks the message shown without the contract")
def test_without_the_contract_it_says_what_to_install(tmp_path, capsys):
    assert cli.main(["targets", "validate", write(tmp_path, "m.json", MESSAGE)]) == cli.EXIT_ERROR
    assert "backtest2live[targets]" in capsys.readouterr().err


@needs_contract
def test_valid_message_passes(tmp_path, capsys):
    assert cli.main(["targets", "validate", write(tmp_path, "m.json", MESSAGE)]) == 0
    out = capsys.readouterr().out
    assert "PASS" in out and "2 symbols, 2 stops" in out and "gross 0.052" in out


@needs_contract
def test_rejected_message_exits_1_with_codes_and_paths(tmp_path, capsys):
    bad = copy.deepcopy(MESSAGE)
    bad["position_count"] = 3
    bad["positions"][1]["target"] = "-0.010"
    assert cli.main(["targets", "validate", write(tmp_path, "m.json", bad), "--json"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["verdict"] == "REJECT"
    assert {(e["code"], e["path"]) for e in result["errors"]} == {
        ("COUNT_MISMATCH", "position_count"),
        ("STOP_EXCEEDS_TARGET", "positions[1].stops"),
    }


@needs_contract
def test_limits_from_flags(tmp_path):
    path = write(tmp_path, "m.json", MESSAGE)
    assert cli.main(["targets", "validate", path, "--max-gross", "0.05"]) == 1
    assert cli.main(["targets", "validate", path, "--max-stops-per-symbol", "1"]) == 1
    assert cli.main(["targets", "validate", path, "--strategy-id", "someone-else"]) == 1


@needs_contract
def test_stop_only_revision_trades_nothing(tmp_path, capsys):
    rev = copy.deepcopy(MESSAGE)
    rev["revision"] = 2
    rev["positions"][1]["stops"] = rev["positions"][1]["stops"][:1]
    args = ["targets", "validate", write(tmp_path, "r.json", rev), "--previous", write(tmp_path, "p.json", MESSAGE)]
    assert cli.main(args) == 0
    assert "Would trade   0 symbols (stops only)" in capsys.readouterr().out


@needs_contract
def test_same_revision_with_a_different_body_is_rejected(tmp_path, capsys):
    changed = copy.deepcopy(MESSAGE)
    changed["positions"][0]["target"] = "0.05"
    args = ["targets", "validate", write(tmp_path, "c.json", changed), "--previous", write(tmp_path, "p.json", MESSAGE),
            "--json"]
    assert cli.main(args) == 1
    assert [e["code"] for e in json.loads(capsys.readouterr().out)["errors"]] == ["REVISION_CONFLICT"]


@needs_contract
def test_unreadable_or_bad_inputs_are_errors_not_verdicts(tmp_path, capsys):
    assert cli.main(["targets", "validate", str(tmp_path / "missing.json")]) == cli.EXIT_ERROR
    assert cli.main(["targets", "validate", write(tmp_path, "m.json", MESSAGE), "--max-gross", "x"]) == cli.EXIT_ERROR
    bad_prev = write(tmp_path, "p.json", {"schema": "nope"})
    assert cli.main(["targets", "validate", write(tmp_path, "m.json", MESSAGE), "--previous", bad_prev]) == cli.EXIT_ERROR


@needs_contract
def test_not_json_is_a_rejection(tmp_path):
    path = tmp_path / "m.json"
    path.write_text("{not json")
    assert cli.main(["targets", "validate", str(path)]) == 1
