"""`bt2live register`: the package it builds and what it says for each answer. Runs on every supported Python:
the load step, which needs 3.12 and the run extra, is replaced by a stub except in the one test that says so."""

import hashlib
import importlib.util
import io
import json
import os
import sys
import threading
import types
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from backtest2live import cli, register

HAS_EXTRA = sys.version_info >= (3, 12) and importlib.util.find_spec("trading_engine_interface") is not None
KEY = "k-secret-value-123"
VERSIONS = {"python": "3.12.0", "backtest2live": "0", "trading-engine-interface": "0.57.1", "numpy": "2.0.0",
            "pandas": None}


def tree(root, name="reg_pkg"):
    pkg = root / name
    (pkg / "sub").mkdir(parents=True)
    (pkg / "__init__.py").write_text("from . import strat\n", encoding="utf-8")
    (pkg / "strat.py").write_text("VALUE = 1\n", encoding="utf-8")
    (pkg / "sub" / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "params.json").write_text('{"lookback": 20}', encoding="utf-8")
    return pkg


def load_check(digest, **over):
    check = {"ok": True, "package": "reg_pkg", "strategy": "Mine", "files": 4, "python": "3.12.8",
             "libraries": {"trading-engine-interface": "0.57.1", "numpy": "2.5.5", "pandas": "3.1.2",
                           "pydantic": "2.14.4"}}
    check.update(over)
    return {"strategy_id": "bk-abc", "digest": digest, "registered_at": "2026-12-24T10:00:00Z", "load_check": check}


class Server:
    """Answers each request with `answer(method, body)` -> (status, json) and records what it got."""

    def __init__(self, answer):
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _answer(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                outer.requests.append((self.command, self.path, dict(self.headers), body))
                status, reply = answer(self.command, body)
                payload = json.dumps(reply).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            do_GET = do_POST = _answer

            def log_message(self, *a):
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/api/runner"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def package(tmp_path, monkeypatch):
    """A package on disk, importable, with the load step stubbed to register one strategy named Mine."""
    tree(tmp_path)
    monkeypatch.syspath_prepend(str(tmp_path))
    registry = types.SimpleNamespace(list_entries=lambda: [types.SimpleNamespace(name="Mine", module="reg_pkg.strat")])
    monkeypatch.setattr(register.runner, "_load", lambda package, path: (None, registry))
    monkeypatch.setenv(register.KEY_ENV, KEY)
    yield tmp_path
    for name in [m for m in sys.modules if m == "reg_pkg" or m.startswith("reg_pkg.")]:
        del sys.modules[name]


def serve(answer):
    return Server(answer)


def echo_digest(method, body):
    return 200, load_check("sha256:" + hashlib.sha256(body).hexdigest())


def main(*argv):
    return cli.main(["register", *argv])


# --- the package ------------------------------------------------------------ #


def test_the_same_source_and_versions_give_the_same_bytes_whenever_built(tmp_path):
    a, b = tree(tmp_path / "one"), tree(tmp_path / "two")
    for path in (b / "strat.py", b / "params.json"):
        os.utime(path, (1_000_000_000, 1_000_000_000))  # another time, another checkout
    os.chmod(b / "strat.py", 0o755)
    first = register.build("reg_pkg", "Mine", register.collect("reg_pkg", str(a), True), VERSIONS)
    second = register.build("reg_pkg", "Mine", register.collect("reg_pkg", str(b), True), VERSIONS)
    assert first[0] == second[0] and first[1] == second[1]
    assert first[1] == "sha256:" + hashlib.sha256(first[0]).hexdigest()
    # The manifest records the versions built with, so other versions give another digest.
    other = dict(VERSIONS, python="3.12.99")
    assert register.build("reg_pkg", "Mine", register.collect("reg_pkg", str(a), True), other)[1] != first[1]
    (b / "strat.py").write_text("VALUE = 2\n", encoding="utf-8")
    assert register.build("reg_pkg", "Mine", register.collect("reg_pkg", str(b), True), VERSIONS)[1] != first[1]


def test_the_zip_holds_the_manifest_and_the_source_and_nothing_else(tmp_path):
    pkg = tree(tmp_path)
    (pkg / "__pycache__").mkdir()
    (pkg / "__pycache__" / "strat.cpython-312.pyc").write_bytes(b"\x00")
    (pkg / "stale.pyc").write_bytes(b"\x00")
    (pkg / ".env").write_text("SECRET=1", encoding="utf-8")
    (pkg / ".git").mkdir()
    (pkg / ".git" / "config.txt").write_text("x", encoding="utf-8")
    blob, _, unpacked = register.build("reg_pkg", "Mine", register.collect("reg_pkg", str(pkg), True), VERSIONS)
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        assert z.namelist() == ["bt2live-package.json", "reg_pkg/__init__.py", "reg_pkg/params.json",
                                "reg_pkg/strat.py", "reg_pkg/sub/__init__.py"]
        assert json.loads(z.read("bt2live-package.json")) == {
            "format": "bt2live.package/1", "package": "reg_pkg", "strategy": "Mine", "built_with": VERSIONS}
        assert {i.date_time for i in z.infolist()} == {(1980, 1, 1, 0, 0, 0)}
    assert unpacked == sum(len((pkg / n).read_bytes()) for n in ("__init__.py", "strat.py", "params.json"))


def test_a_single_module_is_sent_as_one_file(tmp_path):
    module = tmp_path / "solo_mod.py"
    module.write_text("X = 1\n", encoding="utf-8")
    assert register.collect("solo_mod", str(module), False) == [("solo_mod.py", str(module))]


@pytest.mark.parametrize("name,content,message", [
    ("fast.so", b"\x7fELF", "is a compiled file"),
    ("fast.pyd", b"MZ", "is a compiled file"),
    ("model.pkl", b"\x80", "cannot be sent"),
    ("notes.md", b"#", "cannot be sent"),
])
def test_a_file_the_worker_would_refuse_is_named_before_anything_is_sent(tmp_path, name, content, message):
    pkg = tree(tmp_path)
    (pkg / "sub" / name).write_bytes(content)
    with pytest.raises(register.PackageError) as e:
        register.collect("reg_pkg", str(pkg), True)
    assert message in str(e.value) and os.path.join("sub", name) in str(e.value)


@pytest.mark.skipif(not hasattr(os, "symlink") or os.name == "nt", reason="needs symlinks")
def test_symlinks_are_refused_not_followed(tmp_path):
    pkg = tree(tmp_path)
    outside = tmp_path / "outside.py"
    outside.write_text("SECRET = 1\n", encoding="utf-8")
    os.symlink(outside, pkg / "linked.py")
    with pytest.raises(register.PackageError, match="linked.py is a symlink"):
        register.collect("reg_pkg", str(pkg), True)
    os.remove(pkg / "linked.py")
    os.symlink(tmp_path, pkg / "linked_dir")
    with pytest.raises(register.PackageError, match="linked_dir is a symlink"):
        register.collect("reg_pkg", str(pkg), True)


def test_size_and_count_limits_name_the_file(tmp_path, monkeypatch):
    pkg = tree(tmp_path)
    (pkg / "big.csv").write_bytes(os.urandom(4096))
    files = register.collect("reg_pkg", str(pkg), True)
    monkeypatch.setattr(register, "MAX_ZIP_BYTES", 2048)
    with pytest.raises(register.PackageError, match=r"limit is 2,048.*big\.csv"):
        register.build("reg_pkg", "Mine", files, VERSIONS)
    monkeypatch.setattr(register, "MAX_UNPACKED_BYTES", 1024)
    with pytest.raises(register.PackageError, match=r"unpacked, reached at .*big\.csv"):
        register.build("reg_pkg", "Mine", files, VERSIONS)
    monkeypatch.setattr(register, "MAX_FILES", 2)
    with pytest.raises(register.PackageError, match="has 5 files; the limit is 2"):
        register.build("reg_pkg", "Mine", files, VERSIONS)


def test_a_package_with_no_python_is_refused(tmp_path):
    (tmp_path / "empty_pkg").mkdir()
    (tmp_path / "empty_pkg" / "data.json").write_text("{}", encoding="utf-8")
    with pytest.raises(register.PackageError, match="holds no .py file"):
        register.collect("empty_pkg", str(tmp_path / "empty_pkg"), True)


# --- the command ------------------------------------------------------------ #


def test_dry_run_prints_the_digest_and_sends_nothing(package, capsys, monkeypatch):
    monkeypatch.delenv(register.KEY_ENV)  # needs no key, URL or strategy id
    monkeypatch.setattr(register, "_call", lambda *a, **k: pytest.fail("dry-run must not send"))
    assert main("reg_pkg", "--path", str(package), "--dry-run") == 0
    out = capsys.readouterr().out
    assert "Built reg_pkg (nothing sent)" in out and "digest    sha256:" in out and "files     4" in out
    first = out
    assert main("reg_pkg", "--path", str(package), "--dry-run") == 0
    assert capsys.readouterr().out == first


def test_register_posts_the_zip_with_the_key_and_prints_the_load_check(package, capsys):
    server = serve(echo_digest)
    try:
        assert main("reg_pkg", "--path", str(package), "--url", server.url, "--strategy-id", "bk-abc") == 0
    finally:
        server.close()
    (method, path, headers, body), = server.requests
    assert (method, path) == ("POST", "/api/runner/v1/strategies/bk-abc/package")
    assert headers["Authorization"] == f"Bearer {KEY}" and headers["Content-Type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        assert json.loads(z.read("bt2live-package.json"))["strategy"] == "Mine"
    captured = capsys.readouterr()
    lines = captured.out.splitlines()
    assert lines[0] == "Registered reg_pkg for bk-abc"
    assert lines[1] == "  digest    sha256:" + hashlib.sha256(body).hexdigest()
    assert lines[2:5] == ["  strategy  Mine", "  files     4",
                          "  worker    Python 3.12.8 · trading-engine-interface 0.57.1 · numpy 2.5.5 · pandas 3.1.2"]
    assert lines[-1] == "Load check passed. Your code is held in memory only and is gone when the worker stops."
    assert KEY not in captured.out + captured.err


def test_a_library_version_that_differs_from_the_worker_is_a_note_not_a_failure():
    local = {"trading-engine-interface": "0.57.1", "numpy": "2.0.0", "pandas": None}
    text = register.success_text("reg_pkg", "bk-abc", load_check("sha256:x"), local)
    assert "  note: numpy is 2.0.0 here and 2.5.5 on the worker" in text
    assert "trading-engine-interface is" not in text and "pandas is" not in text


def test_the_environment_supplies_url_and_strategy_id_and_missing_ones_are_named(package, capsys, monkeypatch):
    assert main("reg_pkg", "--path", str(package)) == cli.EXIT_ERROR
    assert "set --url or $MM_TARGETS_URL, --strategy-id or $MM_TARGETS_STRATEGY" in capsys.readouterr().err
    monkeypatch.delenv(register.KEY_ENV)
    assert main("reg_pkg", "--path", str(package), "--url", "https://x.test/api/runner", "--strategy-id", "s") == 3
    assert "set $MM_TARGETS_KEY" in capsys.readouterr().err
    monkeypatch.setenv("OTHER_KEY", KEY)
    server = serve(echo_digest)
    monkeypatch.setenv(register.URL_ENV, server.url)
    monkeypatch.setenv(register.STRATEGY_ENV, "bk-env")
    try:
        assert main("reg_pkg", "--path", str(package), "--key-env", "OTHER_KEY") == 0
    finally:
        server.close()
    assert server.requests[0][1].endswith("/v1/strategies/bk-env/package")


def test_a_dotted_name_is_refused_because_only_a_top_level_package_can_be_sent(package, capsys):
    assert main("reg_pkg.strat", "--path", str(package), "--dry-run") == cli.EXIT_ERROR
    assert "Register the top-level package or module, here 'reg_pkg'" in capsys.readouterr().err


def test_plain_http_is_refused_except_for_localhost(package, capsys):
    assert main("reg_pkg", "--path", str(package), "--url", "http://example.com/api/runner",
                "--strategy-id", "s") == cli.EXIT_ERROR
    assert "must be https" in capsys.readouterr().err


def test_a_failed_load_check_prints_the_workers_error_and_exits_3(package, capsys):
    refused = {"detail": "package refused",
               "load_check": {"ok": False, "error": "import_failed", "detail": "ModuleNotFoundError: No module named 'scipy'"}}
    server = serve(lambda method, body: (422, refused))
    try:
        assert main("reg_pkg", "--path", str(package), "--url", server.url, "--strategy-id", "bk-abc") == 3
    finally:
        server.close()
    captured = capsys.readouterr()
    assert "Load check failed" in captured.err and "error   import_failed" in captured.err
    assert "No module named 'scipy'" in captured.err and "Registered" not in captured.out
    assert KEY not in captured.out + captured.err


@pytest.mark.parametrize("status,message", [
    (401, "was not accepted: it is wrong or has been revoked"),
    (403, "this key is for another strategy, not bk-abc"),
    (409, "bk-abc is not a managed strategy"),
    (413, "refused the size"),
    (429, "too many requests"),
    (502, "the worker could not be reached"),
    (503, "temporarily unavailable"),
    (504, "did not answer in time. Run the command again"),
    (500, "unexpected answer HTTP 500"),
])
def test_each_refusal_is_one_sentence_that_says_what_to_do(package, capsys, status, message):
    server = serve(lambda method, body: (status, {"detail": "x"}))
    try:
        assert main("reg_pkg", "--path", str(package), "--url", server.url, "--strategy-id", "bk-abc") == 3
    finally:
        server.close()
    captured = capsys.readouterr()
    assert message in captured.err and captured.err.startswith("error: ") and captured.err.count("\n") == 1
    assert KEY not in captured.out + captured.err and len(server.requests) == 1  # never resent by itself


def test_no_answer_at_all_says_nothing_may_have_been_registered(package, capsys):
    server = serve(echo_digest)
    server.close()  # the port is now closed
    assert main("reg_pkg", "--path", str(package), "--url", server.url, "--strategy-id", "bk-abc") == 3
    assert "no answer from the server" in capsys.readouterr().err


def test_a_digest_the_server_did_not_record_as_sent_is_an_error(package, capsys):
    server = serve(lambda method, body: (200, load_check("sha256:" + "0" * 64)))
    try:
        assert main("reg_pkg", "--path", str(package), "--url", server.url, "--strategy-id", "bk-abc") == 3
    finally:
        server.close()
    assert "do not rely on this registration" in capsys.readouterr().err


@pytest.mark.parametrize("reply,code,text", [
    ({"strategy_id": "bk-abc", "digest": "sha256:ab", "registered_at": "2026-12-24T10:00:00Z", "loaded": True},
     0, "loaded      yes"),
    ({"strategy_id": "bk-abc", "digest": "sha256:ab", "registered_at": "2026-12-24T10:00:00Z", "loaded": False},
     1, "loaded      no: the worker restarted since; register again"),
    ({"strategy_id": "bk-abc", "digest": None, "registered_at": None, "loaded": False},
     1, "Nothing is registered for bk-abc."),
])
def test_status_reads_the_registration_and_loads_no_code(package, capsys, monkeypatch, reply, code, text):
    monkeypatch.setattr(register.runner, "_load", lambda *a: pytest.fail("--status must not import the package"))
    server = serve(lambda method, body: (200, reply))
    try:
        assert main("reg_pkg", "--status", "--url", server.url, "--strategy-id", "bk-abc") == code
    finally:
        server.close()
    (method, path, headers, body), = server.requests
    assert (method, path, body) == ("GET", "/api/runner/v1/strategies/bk-abc/package", b"")
    assert headers["Authorization"] == f"Bearer {KEY}"
    assert text in capsys.readouterr().out


def test_status_with_a_refused_key_is_an_error(package, capsys):
    server = serve(lambda method, body: (401, {"detail": "missing or unknown key"}))
    try:
        assert main("reg_pkg", "--status", "--url", server.url, "--strategy-id", "bk-abc") == cli.EXIT_ERROR
    finally:
        server.close()
    assert "was not accepted" in capsys.readouterr().err


# --- the worker extra -------------------------------------------------------- #


@pytest.mark.parametrize("missing", ["numpy", "pandas"])
def test_a_worker_library_missing_here_names_the_worker_extra_and_sends_nothing(tmp_path, capsys, monkeypatch, missing):
    def no_library(package, path):
        raise ModuleNotFoundError(f"No module named {missing!r}", name=missing)

    monkeypatch.setattr(register.runner, "_load", no_library)
    monkeypatch.setattr(register, "_call", lambda *a, **k: pytest.fail("nothing may be sent"))
    rc = main("reg_pkg", "--path", str(tmp_path), "--dry-run")
    err = capsys.readouterr().err
    assert rc == cli.EXIT_ERROR
    assert "pip install 'backtest2live[worker]'" in err and missing in err


# "pandas.core" is a submodule of a pandas that is installed: the library is here, so the hint would be wrong.
@pytest.mark.parametrize("missing", ["scipy", "pandas.core"])
def test_another_missing_module_is_reported_as_it_is(tmp_path, capsys, monkeypatch, missing):
    def no_module(package, path):
        raise ModuleNotFoundError(f"No module named {missing!r}", name=missing)

    monkeypatch.setattr(register.runner, "_load", no_module)
    rc = main("reg_pkg", "--path", str(tmp_path), "--dry-run")
    err = capsys.readouterr().err
    assert rc == cli.EXIT_ERROR
    assert missing in err and "backtest2live[worker]" not in err


def test_the_worker_extra_pins_every_library_the_worker_has():
    import importlib.metadata

    wanted = [r for r in importlib.metadata.requires("backtest2live") or [] if 'extra == "worker"' in r.replace("'", '"')]
    pinned = {r.split("==")[0].strip().lower().replace("_", "-") for r in wanted if "==" in r.split(";")[0]}
    assert pinned == set(register.LIBRARIES)
    assert all("python_version >= " in r for r in wanted)


# --- the real load step ----------------------------------------------------- #


def test_a_package_that_does_not_load_fails_here_and_sends_nothing(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv(register.KEY_ENV, KEY)
    monkeypatch.setattr(register, "_call", lambda *a, **k: pytest.fail("nothing may be sent"))
    rc = main("no_such_pkg_xyz", "--path", str(tmp_path), "--url", "https://x.test/api/runner", "--strategy-id", "s")
    err = capsys.readouterr().err
    assert rc == cli.EXIT_ERROR
    assert ("no package or module named 'no_such_pkg_xyz'" if sys.version_info >= (3, 12) else "needs Python 3.12+") in err


@pytest.mark.skipif(not HAS_EXTRA, reason="needs Python 3.12+ and the run extra")
def test_with_the_extra_a_real_strategy_is_loaded_packed_and_named(tmp_path, capsys):
    (tmp_path / "bt2live_register_fixture.py").write_text(
        "from trading_engine_interface import BaseStrategyConfig\n"
        "from trading_engine_interface.runtime import register_strategy\n\n\n"
        "class Settings(BaseStrategyConfig):\n    quantity: int = 1\n\n\n"
        "@register_strategy(config=Settings)\nclass RegisterFixtureStrategy:\n    VERSION: int = 1\n",
        encoding="utf-8",
    )
    try:
        assert main("bt2live_register_fixture", "--path", str(tmp_path), "--dry-run") == 0
        out = capsys.readouterr().out
        assert "strategy  RegisterFixtureStrategy" in out and "files     1" in out
        (tmp_path / "two_strategies_fixture.py").write_text(
            "from trading_engine_interface.runtime import register_strategy\n\n\n"
            "@register_strategy\nclass FirstOfTwo:\n    VERSION: int = 1\n\n\n"
            "@register_strategy\nclass SecondOfTwo:\n    VERSION: int = 1\n", encoding="utf-8")
        assert main("two_strategies_fixture", "--path", str(tmp_path), "--dry-run") == cli.EXIT_ERROR
        assert "Pick one with --strategy" in capsys.readouterr().err
    finally:
        from trading_engine_interface.runtime import STRATEGY_REGISTRY

        for name in ("RegisterFixtureStrategy", "FirstOfTwo", "SecondOfTwo"):
            STRATEGY_REGISTRY.unregister(name)
