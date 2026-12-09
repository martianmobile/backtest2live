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
import urllib.request
import zipfile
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


def _read_zip(path):
    try:
        with zipfile.ZipFile(path) as z:
            name = z.namelist()[0]
            with z.open(name) as raw:
                return list(_rows(raw))
    except zipfile.BadZipFile:
        os.remove(path)
        raise SystemExit(f"error: {path} is not a valid zip; it was removed, run again to re-download")


class ArchiveMarket:
    """Reads (and downloads once) the archive files the replay needs."""

    def __init__(self, offline=False, log=print, funding_api=True):
        self.offline = offline
        self.log = log
        self.funding_api = funding_api
        self.notes = []
        self._funding = {}
        self._months = {}

    def _file(self, rel, required=True):
        path = os.path.join(cache_dir(), "data.binance.vision", "data", "futures", "um", rel)
        if os.path.exists(path):
            return path
        if self.offline:
            if not required:
                raise Missing(rel)
            raise SystemExit(f"error: {rel} is not cached and --offline is set (cache: {cache_dir()})")
        url = f"{ARCHIVE}/{rel}"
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

    def _kline_rows(self, kind, symbol, day):
        """Rows for one day: from the monthly file for a finished month (one download a month), else the daily file."""
        today = date.today()
        if (day.year, day.month) < (today.year, today.month):
            key = (kind, symbol, day.year, day.month)
            if key not in self._months:
                if len(self._months) > 256:
                    self._months.clear()
                rel = f"monthly/{kind}/{symbol}/1m/{symbol}-1m-{day.year}-{day.month:02d}.zip"
                try:
                    by_day = {}
                    for row in _read_zip(self._file(rel)):
                        by_day.setdefault(int(row[0]) // DAY_MS, []).append(row)
                    self._months[key] = by_day
                except Missing:
                    self._months[key] = None
            by_day = self._months[key]
            if by_day is not None:
                rows = by_day.get(day_start_ms(day) // DAY_MS)
                if rows is None:
                    raise Missing(f"{kind} {symbol} {day}")
                return rows
        return _read_zip(self._file(f"daily/{kind}/{symbol}/1m/{symbol}-1m-{day.isoformat()}.zip"))

    def day(self, symbol, day):
        """DayBars for one symbol and day, or raise Missing when the archive has no bars for it."""
        start = day_start_ms(day)
        bars = DayBars()
        for kind, prefix in (("klines", ""), ("markPriceKlines", "mark_")):
            for row in self._kline_rows(kind, symbol, day):
                m = (int(row[0]) - start) // MINUTE_MS
                if 0 <= m < 1440:
                    getattr(bars, prefix + "open")[m] = float(row[1])
                    getattr(bars, prefix + "high")[m] = float(row[2])
                    getattr(bars, prefix + "low")[m] = float(row[3])
                    getattr(bars, prefix + "close")[m] = float(row[4])
                    if not prefix and len(row) > 7:
                        bars.quote_volume[m] = float(row[7])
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
        url = f"{FUNDING_API}?symbol={symbol}&startTime={start}&endTime={end - 1}&limit=1000"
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
