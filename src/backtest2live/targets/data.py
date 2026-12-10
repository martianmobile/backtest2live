"""Market data for `bt2live targets replay`: Binance USD-M public archive, cached.

From https://data.binance.vision, downloaded on your machine and cached under
$BT2LIVE_CACHE (default ~/.cache/backtest2live):

- 1-minute trade klines (fills, liquidity) and 1-minute mark-price klines
  (stop triggers, funding, valuation): one file per symbol per month for
  finished months, per day for the current one;
- funding rates, one file per symbol per month. The archive publishes a month
  after it ends, so for the current month the funding endpoint of the Binance
  API is tried instead; if that is unreachable the gap is reported.

Standard library only. The ledger does not import this module: the paper
service passes in its own data.
"""

import csv
import hashlib
import io
import json
import os
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from array import array
from datetime import date, datetime, timedelta, timezone

ARCHIVE = "https://data.binance.vision/data/futures/um"
FUNDING_API = "https://fapi.binance.com/fapi/v1/fundingRate"
MINUTE_MS = 60_000
DAY_MS = 86_400_000


def cache_dir():
    return os.environ.get("BT2LIVE_CACHE") or os.path.join(
        os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "backtest2live")


def day_start_ms(day):
    return int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp() * 1000)


class Missing(Exception):
    """The archive has no file for this symbol and period (not listed yet, delisted, or not published yet)."""


class DayBars:
    """One symbol's 1-minute bars for one UTC day, indexed by minute of day (None where the archive has no bar)."""

    __slots__ = ("open", "high", "low", "close", "quote_volume", "mark_open", "mark_high", "mark_low", "mark_close")

    def __init__(self):
        for name in self.__slots__:
            setattr(self, name, [None] * 1440)

    def last_mark(self):
        return next((m for m in reversed(self.mark_close) if m is not None), None)

    def day_quote_volume(self):
        return sum(v for v in self.quote_volume if v is not None)


def _rows(raw):
    """Kline CSV rows; newer archive files have a header line, older ones do not."""
    for row in csv.reader(io.TextIOWrapper(raw, encoding="utf-8")):
        if row and row[0].strip().isdigit():
            yield row


def _iter_zip(path):
    try:
        with zipfile.ZipFile(path) as z:
            with z.open(z.namelist()[0]) as raw:
                yield from _rows(raw)
    except zipfile.BadZipFile:
        os.remove(path)
        raise SystemExit(f"error: {path} is not a valid zip; it was removed, run again to re-download")


def _read_zip(path):
    return list(_iter_zip(path))


FIELDS = 6  # open_time, open, high, low, close, quote_volume
EPOCH_ORDINAL = date(1970, 1, 1).toordinal()


def _row_values(row):
    return (float(row[0]), float(row[1]), float(row[2]), float(row[3]), float(row[4]),
            float(row[7]) if len(row) > 7 and row[7] else 0.0)


class ArchiveMarket:
    """Reads (and downloads once) the archive files the replay needs."""

    def __init__(self, offline=False, log=print, funding_api=True):
        self.offline = offline
        self.log = log
        self.funding_api = funding_api
        self.notes = []
        self._funding = {}
        self._no_month = set()  # (kind, symbol, year, month) with no monthly file: use daily files

    def _file(self, rel, required=True):
        path = os.path.join(cache_dir(), "data.binance.vision", "data", "futures", "um", rel)
        if os.path.exists(path):
            return path
        if self.offline:
            if not required:
                raise Missing(rel)
            raise SystemExit(f"error: {rel} is not cached and --offline is set (cache: {cache_dir()})")
        url = f"{ARCHIVE}/{urllib.parse.quote(rel)}"  # symbols can be non-ASCII, e.g. Chinese-named contracts
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.log(f"downloading {url}")
        try:
            with urllib.request.urlopen(url + ".CHECKSUM", timeout=60) as r:
                want = r.read().decode().split()[0]
            with urllib.request.urlopen(url, timeout=600) as r:
                body = r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise Missing(rel)
            raise SystemExit(f"error: could not download {url}: HTTP {e.code}")
        except OSError as e:
            raise SystemExit(f"error: could not download {url}: {e}")
        if hashlib.sha256(body).hexdigest() != want:
            raise SystemExit(f"error: checksum mismatch for {url}")
        tmp = path + ".part"
        with open(tmp, "wb") as fh:
            fh.write(body)
        os.replace(tmp, path)
        return path

    def _split_month(self, kind, symbol, year, month):
        """Split a finished month's zip into one compact file per day on disk, once. Returns the folder."""
        folder = os.path.join(cache_dir(), "days", kind, symbol, f"{year}-{month:02d}")
        done = os.path.join(folder, ".done")
        if os.path.exists(done):
            return folder
        rel = f"monthly/{kind}/{symbol}/1m/{symbol}-1m-{year}-{month:02d}.zip"
        path = self._file(rel)  # raises Missing when the archive has no file for the month
        os.makedirs(folder, exist_ok=True)
        by_day = {}
        for row in _iter_zip(path):
            by_day.setdefault(int(row[0]) // DAY_MS, array("d")).extend(_row_values(row))
        for d, values in by_day.items():
            name = os.path.join(folder, f"{date.fromordinal(EPOCH_ORDINAL + d).isoformat()}.bin")
            with open(name + ".part", "wb") as fh:
                values.tofile(fh)
            os.replace(name + ".part", name)
        open(done, "w").close()
        return folder

    def _kline_values(self, kind, symbol, day):
        """Flat array of (open_time, open, high, low, close, quote_volume) for one day.

        A finished month is downloaded once as a monthly file and split into per-day files on disk, so memory
        stays at one day per symbol however long the replay is. The current month reads daily files.
        """
        today = date.today()
        if (day.year, day.month) < (today.year, today.month):
            key = (kind, symbol, day.year, day.month)
            folder = None
            if key not in self._no_month:
                try:
                    folder = self._split_month(kind, symbol, day.year, day.month)
                except Missing:
                    self._no_month.add(key)
            if folder is not None:
                name = os.path.join(folder, f"{day.isoformat()}.bin")
                if not os.path.exists(name):
                    raise Missing(f"{kind} {symbol} {day}")
                values = array("d")
                with open(name, "rb") as fh:
                    values.frombytes(fh.read())
                return values
        values = array("d")
        for row in _iter_zip(self._file(f"daily/{kind}/{symbol}/1m/{symbol}-1m-{day.isoformat()}.zip")):
            values.extend(_row_values(row))
        return values

    def day(self, symbol, day):
        """DayBars for one symbol and day, or raise Missing when the archive has no bars for it."""
        start = day_start_ms(day)
        bars = DayBars()
        for kind, prefix in (("klines", ""), ("markPriceKlines", "mark_")):
            v = self._kline_values(kind, symbol, day)
            for i in range(0, len(v), FIELDS):
                m = (int(v[i]) - start) // MINUTE_MS
                if 0 <= m < 1440:
                    getattr(bars, prefix + "open")[m] = v[i + 1]
                    getattr(bars, prefix + "high")[m] = v[i + 2]
                    getattr(bars, prefix + "low")[m] = v[i + 3]
                    getattr(bars, prefix + "close")[m] = v[i + 4]
                    if not prefix:
                        bars.quote_volume[m] = v[i + 5]
        return bars

    def funding(self, symbol, month):
        """[(ts_ms rounded to the minute, rate)] for a symbol and a (year, month)."""
        key = (symbol, month)
        if key in self._funding:
            return self._funding[key]
        y, mo = month
        out = []
        try:
            for row in _read_zip(self._file(f"monthly/fundingRate/{symbol}/{symbol}-fundingRate-{y}-{mo:02d}.zip",
                                               required=False)):
                out.append((int(row[0]) // MINUTE_MS * MINUTE_MS, float(row[2])))
        except Missing:
            out = self._funding_from_api(symbol, y, mo)
        self._funding[key] = out
        return out

    def _funding_from_api(self, symbol, y, mo):
        start = day_start_ms(date(y, mo, 1))
        end = day_start_ms(date(y + (mo == 12), mo % 12 + 1, 1))
        note = f"funding for {symbol} {y}-{mo:02d} is not in the archive"
        if not self.funding_api or self.offline:
            self.notes.append(note + "; not applied")
            return []
        query = urllib.parse.urlencode({"symbol": symbol, "startTime": start, "endTime": end - 1, "limit": 1000})
        url = f"{FUNDING_API}?{query}"
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                data = json.loads(r.read())
        except (OSError, ValueError) as e:
            self.notes.append(f"{note} and the funding API was unreachable ({e}); not applied")
            return []
        return [(int(x["fundingTime"]) // MINUTE_MS * MINUTE_MS, float(x["fundingRate"])) for x in data]


def days(first, last):
    d = first
    while d <= last:
        yield d
        d += timedelta(days=1)
