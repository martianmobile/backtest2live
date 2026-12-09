"""TargetsClient and `bt2live targets send/command/state` against a local HTTP server."""

import importlib.util
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from backtest2live import cli
from backtest2live.targets import TargetsClient, TargetsError

HAS_CONTRACT = sys.version_info >= (3, 12) and importlib.util.find_spec("trading_engine_interface") is not None
if HAS_CONTRACT:
    HAS_CONTRACT = importlib.util.find_spec("trading_engine_interface.targets") is not None
needs_contract = pytest.mark.skipif(not HAS_CONTRACT, reason="needs trading-engine-interface 0.57+ (targets extra)")

MESSAGE = {
    "schema": "targets/v1", "strategy_id": "s1", "venue": "binance-usdm", "as_of": "2026-12-08", "revision": 1,
    "sent_at": "2026-12-08T00:10:00Z", "config_version": "c1", "unit": "weight", "position_count": 1,
    "positions": [{"symbol": "ETHUSDT", "target": "0.04"}],
}
ACCEPTED = {"status": "accepted", "message_id": "m1", "received_at": "2026-12-08T00:10:01Z",
            "executes_at": "2026-12-08T00:11:00Z", "errors": [], "warnings": []}


class Server:
    """Answers from a script of (status, body) per request and records what it got."""

    def __init__(self, script):
        self.script = list(script)
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _answer(self):
                n = int(self.headers.get("Content-Length") or 0)
                outer.requests.append((self.command, self.path, dict(self.headers), self.rfile.read(n)))
                status, body = outer.script.pop(0) if outer.script else (500, {})
                payload = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            do_GET = do_POST = _answer

            def log_message(self, *a):
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()


@pytest.fixture
def server():
    made = []

    def make(*script):
        s = Server(script)
        made.append(s)
        return s

    yield make
    for s in made:
        s.close()


def client(url, **kw):
    kw.setdefault("check", False)
    return TargetsClient(url, "secret", "s1", backoff=0.0, **kw)


def test_send_posts_with_auth_and_retries_on_503(server):
    s = server((503, {}), (200, ACCEPTED))
    reply = client(s.url).send(MESSAGE)
    status = reply.status if hasattr(reply, "status") else reply["status"]
    assert status == "accepted"
    assert len(s.requests) == 2
    method, path, headers, body = s.requests[1]
    assert (method, path) == ("POST", "/v1/strategies/s1/targets")
    assert headers["Authorization"] == "Bearer secret"
    assert json.loads(body) == MESSAGE
    assert s.requests[0][3] == body  # a retry resends the identical body


def test_422_comes_back_as_a_reply_not_an_exception(server):
    rejected = {"status": "rejected", "errors": [{"code": "COUNT_MISMATCH", "path": "position_count",
                                                  "detail": "x"}], "warnings": []}
    s = server((422, rejected))
    reply = client(s.url).send(MESSAGE)
    status = reply.status if hasattr(reply, "status") else reply["status"]
    assert status == "rejected" and len(s.requests) == 1


def test_auth_error_raises_without_retry(server):
    s = server((401, {"detail": "bad key"}))
    with pytest.raises(TargetsError) as e:
        client(s.url).send(MESSAGE)
    assert e.value.status == 401 and len(s.requests) == 1


def test_gives_up_after_retries(server):
    s = server(*[(502, {})] * 5)
    with pytest.raises(TargetsError):
        client(s.url, retries=2).send(MESSAGE)
    assert len(s.requests) == 3


def test_command_keeps_one_id_across_retries(server):
    s = server((503, {}), (200, ACCEPTED))
    client(s.url).command("flatten")
    ids = [json.loads(r[3])["command_id"] for r in s.requests]
    assert len(ids) == 2 and ids[0] == ids[1]
    assert s.requests[1][1] == "/v1/strategies/s1/commands"


@pytest.mark.parametrize("url", ["http://paper.example.com", "http://localhost.example.com",
                                 "http://127.0.0.1.example.com", "ftp://localhost"])
def test_plain_http_is_refused_except_localhost(url):
    with pytest.raises(ValueError):
        TargetsClient(url, "k", "s1")


@needs_contract
def test_send_checks_locally_and_sends_nothing_on_reject(server):
    from backtest2live.targets import TargetsRejected

    s = server((200, ACCEPTED))
    bad = dict(MESSAGE, position_count=2)
    with pytest.raises(TargetsRejected) as e:
        client(s.url, check=True).send(bad)
    assert e.value.issues[0].code == "COUNT_MISMATCH" and s.requests == []
    reply = client(s.url, check=True).send(MESSAGE)
    assert reply.status == "accepted" and reply.executes_at is not None


@pytest.mark.skipif(HAS_CONTRACT, reason="checks the message when the contract is missing")
def test_send_without_contract_needs_check_off(server):
    s = server((200, ACCEPTED))
    with pytest.raises(TargetsError, match="targets"):
        client(s.url, check=True).send(MESSAGE)


def test_cli_send_state_and_command(server, tmp_path, monkeypatch, capsys):
    s = server((200, ACCEPTED), (200, {"positions": {"ETHUSDT": "1.0"}}), (200, ACCEPTED))
    path = tmp_path / "m.json"
    path.write_text(json.dumps(MESSAGE))
    monkeypatch.setenv("MM_TARGETS_KEY", "secret")
    common = ["--url", s.url, "--strategy-id", "s1"]
    assert cli.main(["targets", "send", str(path), "--no-check"] + common) == 0
    assert cli.main(["targets", "state"] + common) == 0
    assert cli.main(["targets", "command", "pause"] + common) == 0
    assert [r[1] for r in s.requests] == ["/v1/strategies/s1/targets", "/v1/strategies/s1/state",
                                         "/v1/strategies/s1/commands"]
    assert '"ETHUSDT"' in capsys.readouterr().out


def test_cli_send_needs_a_key(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("MM_TARGETS_KEY", raising=False)
    path = tmp_path / "m.json"
    path.write_text(json.dumps(MESSAGE))
    assert cli.main(["targets", "send", str(path), "--url", "https://x", "--strategy-id", "s1"]) == 3
    assert "MM_TARGETS_KEY" in capsys.readouterr().err


@needs_contract
def test_cli_schema_prints_the_three_schemas(capsys):
    assert cli.main(["targets", "schema"]) == 0
    assert set(json.loads(capsys.readouterr().out)) == {"target_message", "book_command", "reply"}
