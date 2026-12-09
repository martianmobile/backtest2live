"""A small client for the targets/v1 REST API.

    from backtest2live.targets import TargetsClient

    client = TargetsClient(base_url, key=os.environ["MM_TARGETS_KEY"], strategy_id="team-a-01")
    reply = client.send(message)    # checks locally, POSTs, retries safely
    state = client.state()          # positions, live stops, stops fired since your last message
    client.command("flatten")

REST is the contract; this wraps it so every sender gets the same auth, retry
and idempotency handling. Resending is safe: the receiver treats the same
strategy_id, as_of and revision with the same body as one message, and a
command by its command_id. So `send` retries on network errors, 429 and 5xx,
and never on 4xx.

`send` runs the receiver's checks first (Python 3.12+ and the targets extra) and
raises TargetsRejected without sending when they fail. A 409 or 422 from the
receiver comes back as a reply with status `rejected`, not as an exception.
Standard library only.
"""

import importlib
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone

RETRY_STATUS = {429, 500, 502, 503, 504}
REPLY_STATUS = {200, 201, 409, 422}


class TargetsError(Exception):
    """The request failed: auth, not found, or retries used up. `status` is the HTTP status, None for a network error."""

    def __init__(self, message, status=None, body=None):
        super().__init__(message)
        self.status = status
        self.body = body


class TargetsRejected(TargetsError):
    """The local checks failed; nothing was sent. `issues` holds the contract's TargetIssue list."""

    def __init__(self, issues):
        super().__init__("message would be rejected: " + "; ".join(f"{i.code} at {i.path or 'message'}: {i.detail}"
                                                                     for i in issues))
        self.issues = issues


def _contract():
    if sys.version_info < (3, 12):
        return None
    try:
        return importlib.import_module("trading_engine_interface.targets")
    except ImportError:
        return None


def _body(message):
    if hasattr(message, "model_dump_json"):
        return message.model_dump_json(by_alias=True).encode()
    if isinstance(message, dict):
        return json.dumps(message, separators=(",", ":")).encode()
    if isinstance(message, str):
        return message.encode()
    if isinstance(message, bytes):
        return message
    raise TypeError("message must be a dict, JSON text or bytes, or a targets/v1 model")


class TargetsClient:
    def __init__(self, base_url, key, strategy_id, *, timeout=15.0, retries=4, backoff=0.5, check=True,
                 limits=None, user_agent=None):
        u = urllib.parse.urlsplit(base_url)
        if not (u.scheme == "https" or (u.scheme == "http" and u.hostname in ("localhost", "127.0.0.1", "::1"))):
            raise ValueError("base_url must be https (http only for localhost)")
        self.base_url = base_url.rstrip("/")
        self.key = key
        self.strategy_id = strategy_id
        self.timeout = timeout
        self.retries = retries
        self.backoff = backoff
        self.check = check
        self.limits = limits
        from backtest2live import __version__

        self.user_agent = user_agent or f"backtest2live/{__version__}"

    # --- transport -------------------------------------------------------

    def _url(self, leaf):
        return f"{self.base_url}/v1/strategies/{self.strategy_id}/{leaf}"

    def _request(self, method, leaf, body=None):
        headers = {"Authorization": f"Bearer {self.key}", "Accept": "application/json",
                   "User-Agent": self.user_agent}
        if body is not None:
            headers["Content-Type"] = "application/json"
        url = self._url(leaf)
        last = None
        for attempt in range(self.retries + 1):
            if attempt:
                time.sleep(self.backoff * 2 ** (attempt - 1))
            req = urllib.request.Request(url, data=body, method=method, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    return r.status, r.read()
            except urllib.error.HTTPError as e:
                payload = e.read()
                if e.code in REPLY_STATUS:
                    return e.code, payload
                if e.code in RETRY_STATUS:
                    last = TargetsError(f"{method} {url}: HTTP {e.code}", e.code, payload)
                    continue
                raise TargetsError(f"{method} {url}: HTTP {e.code} {payload[:300]!r}", e.code, payload)
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                last = TargetsError(f"{method} {url}: {e}", None, None)
        raise TargetsError(f"{last} (gave up after {self.retries + 1} attempts)", last.status, last.body)

    def _reply(self, status, payload):
        try:
            data = json.loads(payload) if payload else {}
        except ValueError:
            raise TargetsError(f"HTTP {status} with a body that is not JSON: {payload[:300]!r}", status, payload)
        contract = _contract()
        if contract is not None and isinstance(data, dict) and "status" in data:
            return contract.TargetReply.model_validate(data)
        return data

    # --- API -------------------------------------------------------------

    def send(self, message):
        """POST one target message. Returns the receiver's reply (TargetReply when the contract is installed)."""
        body = _body(message)
        if self.check:
            contract = _contract()
            if contract is None:
                raise TargetsError("local checks need Python 3.12+ and trading-engine-interface 0.57+: "
                                   "pip install 'backtest2live[targets]', or pass check=False")
            kwargs = {"expected_strategy_id": self.strategy_id}
            if self.limits is not None:
                kwargs["limits"] = self.limits
            result = contract.check_message(body, **kwargs)
            if not result.ok:
                raise TargetsRejected(result.errors)
        return self._reply(*self._request("POST", "targets", body))

    def command(self, command, command_id=None, sent_at=None):
        """POST a book command: flatten, pause or resume. One command_id per call, so a retry is the same command."""
        if command not in ("flatten", "pause", "resume"):
            raise ValueError(f"unknown command {command!r}: flatten, pause or resume")
        body = {
            "command_id": command_id or str(uuid.uuid4()),
            "strategy_id": self.strategy_id,
            "command": command,
            "sent_at": sent_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        }
        return self._reply(*self._request("POST", "commands", json.dumps(body).encode()))

    def state(self):
        """Current positions, live stops, stops fired since the last message, recent fills."""
        return self._reply(*self._request("GET", "state"))

    def record(self):
        """Messages, fills, stop events, funding and daily equity."""
        return self._reply(*self._request("GET", "record"))
