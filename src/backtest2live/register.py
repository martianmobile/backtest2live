"""backtest2live · register — send the strategy you backtested to the hosted paper worker.

    bt2live register my_strategy --strategy-id <your strategy id>

`my_strategy` is the same package or module `bt2live run` loads. The command
imports it here first, so a package that would not load fails on your machine
and nothing is sent. It then packs the source into one zip, uploads it with
your key, and prints the worker's load check.

What is sent: the `.py` files of the package and plain data files next to them
(.json .csv .txt .yaml .yml .toml), plus a small manifest. Nothing else on your
machine is read. The worker holds the code in memory only; it is gone when the
worker stops, and you register again.

The zip is deterministic: the same source built with the same Python,
backtest2live and library versions gives the same digest. The manifest records
those versions, so a build with other versions has another digest. `--dry-run`
builds the zip and prints the digest without sending anything.

Loading needs Python 3.12 and the `run` extra: pip install 'backtest2live[run]'. The
`worker` extra adds numpy and pandas at the worker's versions. Standard library only otherwise.
"""

import hashlib
import importlib.metadata
import importlib.util
import io
import json
import os
import platform
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile

from backtest2live import run as runner

URL_ENV = "MM_TARGETS_URL"
KEY_ENV = "MM_TARGETS_KEY"
STRATEGY_ENV = "MM_TARGETS_STRATEGY"

FORMAT = "bt2live.package/1"
MANIFEST = "bt2live-package.json"
MAX_ZIP_BYTES = 1_048_576
MAX_UNPACKED_BYTES = 8 * 1_048_576
MAX_FILES = 500
DATA_SUFFIXES = (".json", ".csv", ".txt", ".yaml", ".yml", ".toml")
COMPILED_SUFFIXES = (".so", ".pyd", ".dylib", ".dll")
BYTECODE_SUFFIXES = (".pyc", ".pyo")
# The libraries a hosted strategy may import, compared with the worker's after a load.
LIBRARIES = ("trading-engine-interface", "numpy", "pandas")
WORKER_HINT = ("the hosted worker has {name}, but it is not installed here, and the package is loaded here first: "
               "pip install 'backtest2live[worker]'")
TIMEOUT_S = 90.0
EXIT_NOT_LOADED = 1


class PackageError(Exception):
    """The package cannot be registered as it is. Nothing was sent."""


def add_arguments(p):
    p.add_argument("package", help="Importable package or module that registers your strategy (e.g. my_strategy)")
    p.add_argument("--path", default=".", help="Directory that contains the package (default: current directory)")
    p.add_argument("--strategy", help="Strategy class name. Needed only when the package registers more than one")
    p.add_argument("--url", "--base-url", dest="url", help=f"API base URL (default: ${URL_ENV})")
    p.add_argument("--strategy-id", help=f"Your strategy id (default: ${STRATEGY_ENV})")
    p.add_argument("--key-env", default=KEY_ENV, help=f"Environment variable holding your key (default: {KEY_ENV})")
    p.add_argument("--dry-run", action="store_true",
                   help="Build the package and print its digest, file count and size. Sends nothing; needs no key")
    p.add_argument("--status", action="store_true",
                   help="Show what is registered for the strategy id and whether the worker holds it now. "
                        "Loads and sends no code")


def _fail(message):
    raise SystemExit(f"error: {message}")


# --- the package ------------------------------------------------------------ #


def _version(dist):
    try:
        return importlib.metadata.version(dist)
    except importlib.metadata.PackageNotFoundError:
        return None


def built_with():
    from backtest2live import __version__

    return {"python": platform.python_version(), "backtest2live": __version__,
            **{name: _version(name) for name in LIBRARIES}}


def source_root(package):
    """Where the imported package's source is: (path, True for a package directory or False for one module)."""
    spec = importlib.util.find_spec(package)
    if spec is None:
        raise PackageError(f"no package or module named {package!r}")
    if spec.submodule_search_locations:
        return os.path.abspath(list(spec.submodule_search_locations)[0]), True
    if not spec.origin or not spec.origin.endswith(".py"):
        raise PackageError(f"{package!r} is not Python source ({spec.origin}). Only source packages can be registered")
    return os.path.abspath(spec.origin), False


def collect(package, root, is_dir):
    """The files to send, as sorted (zip name, path on disk). Raises PackageError naming the first file refused."""
    if not is_dir:
        if os.path.islink(root):
            raise PackageError(f"{root} is a symlink. Register the real file")
        return [(f"{package}.py", root)]
    if os.path.islink(root):
        raise PackageError(f"{root} is a symlink. Register the real directory")
    files = []
    for folder, dirs, names in os.walk(root):
        for d in list(dirs):
            if os.path.islink(os.path.join(folder, d)):
                raise PackageError(f"{os.path.join(folder, d)} is a symlink. Symlinks are not followed or sent")
        dirs[:] = sorted(d for d in dirs if d != "__pycache__" and not d.startswith("."))
        for name in sorted(names):
            path = os.path.join(folder, name)
            lower = name.lower()
            if name.startswith(".") or lower.endswith(BYTECODE_SUFFIXES):
                continue
            if os.path.islink(path):
                raise PackageError(f"{path} is a symlink. Symlinks are not followed or sent")
            if lower.endswith(COMPILED_SUFFIXES):
                raise PackageError(f"{path} is a compiled file. The worker loads Python source only")
            if not lower.endswith((".py",) + DATA_SUFFIXES):
                raise PackageError(f"{path} cannot be sent. A package holds .py files and plain data files "
                                   f"({' '.join(DATA_SUFFIXES)}); move it out of the package or delete it")
            relative = os.path.relpath(path, root).replace(os.sep, "/")
            files.append((f"{package}/{relative}", path))
    if not any(name.endswith(".py") for name, _ in files):
        raise PackageError(f"{root} holds no .py file")
    return sorted(files)


def _entry(archive, name, data):
    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.create_system = 3  # the same bytes whether built on Windows or not
    info.external_attr = 0o100644 << 16
    archive.writestr(info, data, compresslevel=9)


def build(package, strategy, files, versions=None):
    """The zip and its digest: (bytes, 'sha256:…', unpacked size). Same files and versions, same bytes."""
    if len(files) > MAX_FILES:
        raise PackageError(f"the package has {len(files)} files; the limit is {MAX_FILES}")
    manifest = {"format": FORMAT, "package": package, "strategy": strategy,
                "built_with": built_with() if versions is None else versions}
    buffer, unpacked = io.BytesIO(), 0
    with zipfile.ZipFile(buffer, "w") as archive:
        _entry(archive, MANIFEST, json.dumps(manifest, sort_keys=True, indent=2).encode())
        for name, path in files:
            with open(path, "rb") as f:
                data = f.read()
            unpacked += len(data)
            if unpacked > MAX_UNPACKED_BYTES:
                raise PackageError(f"the package is over {MAX_UNPACKED_BYTES // 1_048_576} MiB unpacked, reached at "
                                   f"{path}. Send code, not data: the worker gives your strategy its market data")
            _entry(archive, name, data)
    blob = buffer.getvalue()
    if len(blob) > MAX_ZIP_BYTES:
        biggest = max(files, key=lambda f: os.path.getsize(f[1]))[1]
        raise PackageError(f"the package is {len(blob):,} bytes zipped; the limit is {MAX_ZIP_BYTES:,}. "
                           f"The largest file is {biggest}")
    return blob, "sha256:" + hashlib.sha256(blob).hexdigest(), unpacked


# --- the request ------------------------------------------------------------ #


def _endpoint(url, strategy_id):
    u = urllib.parse.urlsplit(url)
    if not (u.scheme == "https" or (u.scheme == "http" and u.hostname in ("localhost", "127.0.0.1", "::1"))):
        _fail("the API base URL must be https (http only for localhost)")
    return f"{url.rstrip('/')}/v1/strategies/{urllib.parse.quote(strategy_id, safe='')}/package"


def _call(method, url, key, body=None):
    """(status, parsed JSON or {}). status is None when no answer came."""
    from backtest2live import __version__

    headers = {"Authorization": f"Bearer {key}", "Accept": "application/json",
               "User-Agent": f"backtest2live/{__version__}"}
    if body is not None:
        headers["Content-Type"] = "application/zip"
    request = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_S) as r:
            status, payload = r.status, r.read()
    except urllib.error.HTTPError as e:
        status, payload = e.code, e.read()
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        return None, {"detail": str(getattr(e, "reason", e))}
    try:
        data = json.loads(payload) if payload else {}
    except ValueError:
        data = {}
    return status, data if isinstance(data, dict) else {}


def _refusal(status, data, strategy_id, key_env):
    """One sentence for an answer that is not a result."""
    if status is None:
        return f"no answer from the server ({data.get('detail')}). Nothing may have been registered; run the command again"
    return {
        401: f"the key in ${key_env} was not accepted: it is wrong or has been revoked. Check it, or ask us for a new link",
        403: f"this key is for another strategy, not {strategy_id}. Check --strategy-id",
        404: "the server does not know this address. Check --url; it ends in /api/runner",
        409: f"{strategy_id} is not a managed strategy, so it takes no package. Check --strategy-id",
        413: f"the server refused the size. The limit is {MAX_ZIP_BYTES:,} bytes zipped",
        429: "too many requests. Wait a minute and run the command again",
        502: "the worker could not be reached. Nothing was registered; run the command again in a minute, and tell us "
             "if it repeats",
        503: "the service is temporarily unavailable. Nothing was registered; run the command again in a minute",
        504: "the worker did not answer in time. Run the command again; registering the same package twice is safe",
    }.get(status, f"unexpected answer HTTP {status}: {str(data.get('detail', ''))[:300]}")


def _connection(args, need_key=True):
    url = args.url or os.environ.get(URL_ENV)
    sid = args.strategy_id or os.environ.get(STRATEGY_ENV)
    key = os.environ.get(args.key_env)
    missing = [what for what, v in (("--url or $" + URL_ENV, url), ("--strategy-id or $" + STRATEGY_ENV, sid),
                                    ("$" + args.key_env, key if need_key else True)) if not v]
    if missing:
        _fail(f"set {', '.join(missing)}")
    return _endpoint(url, sid), sid, key


# --- output ----------------------------------------------------------------- #


def success_text(package, strategy_id, reply, local):
    check = reply.get("load_check") or {}
    libraries = check.get("libraries") or {}
    worker = " · ".join([f"Python {check.get('python', '?')}"]
                        + [f"{name} {libraries[name]}" for name in LIBRARIES if libraries.get(name)])
    lines = [
        f"Registered {package} for {strategy_id}",
        f"  digest    {reply.get('digest')}",
        f"  strategy  {check.get('strategy')}",
        f"  files     {check.get('files')}",
        f"  worker    {worker}",
    ]
    for name in LIBRARIES:
        mine, theirs = local.get(name), libraries.get(name)
        if mine and theirs and mine != theirs:
            lines.append(f"  note: {name} is {mine} here and {theirs} on the worker")
    lines.append("Load check passed. Your code is held in memory only and is gone when the worker stops.")
    return "\n".join(lines)


def _status(args):
    url, sid, key = _connection(args)
    status, data = _call("GET", url, key)
    if status != 200:
        _fail(_refusal(status, data, sid, args.key_env))
    if not data.get("digest"):
        print(f"Nothing is registered for {sid}.")
        return EXIT_NOT_LOADED
    loaded = bool(data.get("loaded"))
    print(f"{sid}\n  digest      {data['digest']}\n  registered  {data.get('registered_at')}\n"
          f"  loaded      {'yes' if loaded else 'no: the worker restarted since; register again'}")
    return 0 if loaded else EXIT_NOT_LOADED


def run(args):
    if args.status:
        return _status(args)
    if "." in args.package:
        _fail(f"{args.package!r} is a module inside a package. Register the top-level package or module, "
              f"here {args.package.split('.')[0]!r}, with --strategy to pick the class")
    if not args.dry_run:
        url, sid, key = _connection(args)  # before the import: a missing key should not cost a package load
    try:
        _, registry = runner._load(args.package, args.path)
    except ModuleNotFoundError as e:
        # A dotted name is a submodule of a library that is installed, so only the bare name means "not here".
        if e.name in {name.replace("-", "_") for name in LIBRARIES}:
            _fail(WORKER_HINT.format(name=e.name))
        raise
    strategy = runner._pick_strategy(registry, args.package, args.strategy)
    try:
        root, is_dir = source_root(args.package)
        files = collect(args.package, root, is_dir)
        local = built_with()
        blob, digest, unpacked = build(args.package, strategy, files, local)
    except PackageError as e:
        _fail(str(e))

    if args.dry_run:
        print(f"Built {args.package} (nothing sent)\n  digest    {digest}\n  strategy  {strategy}\n"
              f"  files     {len(files)}\n  size      {len(blob):,} bytes zipped, {unpacked:,} unpacked")
        return 0

    status, data = _call("POST", url, key, blob)
    if status == 200:
        if data.get("digest") != digest:
            _fail(f"the server recorded {data.get('digest')}, but this package is {digest}. Tell us; do not rely on "
                  "this registration")
        print(success_text(args.package, sid, data, local))
        return 0
    if status == 422:
        check = data.get("load_check") or {}
        print(f"Load check failed. Nothing changed on the worker: what was loaded before still is.\n"
              f"  error   {check.get('error', 'refused')}\n"
              f"  detail  {check.get('detail') or data.get('detail') or ''}", file=sys.stderr)
        return 3
    _fail(_refusal(status, data, sid, args.key_env))
