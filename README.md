# backtest2live

[![CI](https://github.com/martianmobile/backtest2live/actions/workflows/ci.yml/badge.svg)](https://github.com/martianmobile/backtest2live/actions/workflows/ci.yml)

**Take a strategy from backtest to live on one contract, and find out on the way where the backtest flatters it.**

A backtest is a claim. Live trading tests the fills, the costs and the overfitting all at once, and any one of them can sink a strategy that worked in simulation. `backtest2live` is the path between the two:

1. **Write** the strategy once against [`trading-engine-interface`](https://pypi.org/project/trading-engine-interface/), the same strategy contract the Martian Mobile engine runs on paper and live. ([`run`](#run-backtest-a-strategy-written-against-the-published-contract) has the details.)
2. **Backtest** it on your machine with `bt2live run`.
3. **Check** the result where backtests usually lie: resting-order fills (`fill-gap`), taker costs (`cost-gap`) and sweep overfitting (`convergence`). `preflight` puts every check in one report.
4. **Share** a performance sheet that says where its numbers came from (`tearsheet`).
5. **Go live** with the same code: paper first, then live capital, with the record kept on our infrastructure, so it can be checked. [Earn capital with a strategy](https://martianmobile.com/start?intent=build&utm_source=github&utm_medium=readme&utm_campaign=backtest2live).

Already have a backtest from another engine? Skip steps 1 and 2: `bt2live import` turns a NautilusTrader, LEAN, backtrader, vectorbt, freqtrade or Hummingbot export into the order log the checks read.

Everything here runs locally on your files and public market data, and sends nothing to us. It is the public, MIT-licensed version of checks used in live crypto trading research at [Martian Mobile](https://martianmobile.com). What is coming next: [ROADMAP.md](ROADMAP.md).

---

## Quickstart

**Backtest a strategy** (Python 3.12+). This runs the example strategy that ships with the contract on the last day of public OKX candles:

```bash
pip install 'backtest2live[run]'
bt2live run trading_engine_interface.examples.touch_bid_strategy --pair BTC-USDT --days 1
```

```
Strategy      TouchBidStrategy on BTC-USDT
Candles       okx 5m, 288 decide() calls
Orders        109 placed: 108 filled, 0 canceled, 0 rejected, 1 still open
...
Fill model: candle replay. A resting order fills in full when a later candle reaches its price, with
no queue. This is the optimistic end of the fill band; the real fill rate is lower.
```

Swap in your own package (`bt2live run my_strategy --pair BTC-USDT --days 7`) once it registers a strategy; see [`run`](#run-backtest-a-strategy-written-against-the-published-contract).

**Check a backtest you already have** (Python 3.9+):

```bash
pip install 'backtest2live[data]'
bt2live import nautilus orders_report.csv -o orders.csv                 # or lean, freqtrade, vectorbt, ...
bt2live fill-gap orders.csv --venue bybit-linear --pair BTCUSDT          # resting orders vs a queue proxy
bt2live cost-gap orders.csv --venue bybit-linear --pair BTCUSDT          # taker orders vs the real book
bt2live convergence sweep.csv --metric sharpe_oos                        # is the best variant real?
bt2live preflight --results sweep.csv --orders orders.csv --venue bybit-linear --pair BTCUSDT --out preflight
```

Each check prints a verdict with the numbers behind it; `--json` gives the same result machine-readable, and the exit code carries the verdict so CI can gate on it.

---

## Why

A backtest usually flatters a strategy in three places:

- **Resting orders.** Most engines fill a limit order the moment price touches it, as if it were first in line. On ten days of public BTCUSDT best-bid/ask and trade data (March 2024), that rule grants three fills for every two a queue-aware rule allows (40.2% vs 27.2% of joins at the best price). The extra fills are not random: they are the touches that bounced without clearing the queue, and in a toy strategy in the article linked below they lose far less per fill than the fills a queue allows, so the backtest overstates edge as well as fill rate.
- **Taker orders.** Bar-based backtests book market orders at the bar's price or the mid. A live order pays the spread, walks past the touch when it is larger than the displayed size, and arrives late.
- **Parameter sweeps.** The best variant of a sweep is often the luckiest one. Without a stability check it looks like an edge.

Each check below takes one of these on your own files: `fill-gap` re-runs your resting orders against public top-of-book and trade data, `cost-gap` re-prices your taker orders against top-of-book at arrival, and `convergence` reads your sweep results. The full method, data, tables and a script to reproduce the resting-order result: [Fill at Touch Is a Backtest Lie](https://martianmobile.com/insights/article-4-fill-at-touch?utm_source=github&utm_medium=readme&utm_campaign=fill-gap).

---

## Commands

| Command | What it does |
|---------|--------------|
| [`bt2live run`](#run-backtest-a-strategy-written-against-the-published-contract) | Backtest a strategy written against the published [strategy contract](https://pypi.org/project/trading-engine-interface/) on public candles, locally. Fills are the optimistic end of the band. Python 3.12+. |
| [`bt2live register`](#register-send-the-strategy-you-backtested-to-hosted-paper) | Send the package `run` backtested to the hosted paper worker: loads it here first, packs the source into one zip, uploads it with your key and prints the worker's load check. Python 3.12+. |
| [`bt2live import`](#import-your-engines-export-as-the-order-log-the-checks-read) | Convert an engine's export (NautilusTrader, LEAN, backtrader, vectorbt, freqtrade, Hummingbot) into the order log the checks read. |
| [`bt2live fill-gap`](#fill-gap-do-your-backtests-passive-fills-survive-a-queue) | Re-run your backtest's resting orders under a queue proxy on top-of-book and trades → your fill rate vs the proxy's: **CONSISTENT / OVERSTATED**. |
| [`bt2live cost-gap`](#cost-gap-what-would-your-taker-orders-have-paid) | Re-price your backtest's taker orders (market, or limits that cross) on top-of-book at arrival, with latency → what they would have paid vs what the backtest booked: **CONSISTENT / OVERSTATED**. The check for bar-based backtests. |
| [`bt2live convergence`](#convergence-has-your-variant-sweep-converged) | Read a variant parameter sweep → measure dispersion, IS/OOS rank stability, and parameter-plateau structure → verdict: **CONVERGED / ITERATE / KILL**. |
| [`bt2live preflight`](#preflight-every-check-in-one-report) | Every check above in one report: out-of-sample, execution realism, capacity, risk, each **pass / warn / fail / not run**. |
| [`bt2live tearsheet`](#tearsheet-one-sheet-labelled-with-where-its-numbers-came-from) | One shareable performance sheet (Markdown, HTML, JSON) whose header says where the numbers came from: **backtest** or **self-reported live**. |
| [`bt2live targets validate`](#targets-validate-check-a-target-position-message-before-you-send-it) | For a strategy that runs on its own server and sends target positions: check a `targets/v1` message offline with the receiver's own checks, codes and field paths → **PASS / REJECT**. Python 3.12+. |
| [`bt2live targets replay`](#targets-replay-price-your-message-history-with-the-paper-ledger) | Price your history of `targets/v1` messages with the paper ledger on the Binance USD-M public archive and compare with your own daily returns → **REPRODUCED / CLOSE / DIVERGENT**. `send`, `state` and `command` talk to the paper API with the same package. |

`bt2live mcp` serves `convergence`, `fill-gap` and `cost-gap` as MCP tools ([Install](#install)).

---

## Install

```bash
pip install backtest2live
```

The core has no runtime dependencies (Python 3.9+); `convergence`, `import`, `tearsheet` and `preflight` run on it. `fill-gap` and `cost-gap` need numpy and pandas (without them, `preflight` marks those two sections *not run*):

```bash
pip install 'backtest2live[data]'
```

`run` needs Python 3.12 or later and the strategy contract:

```bash
pip install 'backtest2live[run]'
```

**Claude Code plugin.** This repo is also a plugin marketplace. From inside Claude Code:

```
/plugin marketplace add martianmobile/backtest2live
/plugin install backtest2live@martianmobile
```

Then ask *"are these variants converged?"* or run `/convergence results.csv --metric sharpe_oos`. The skill installs the CLI if it is missing.

**Any MCP client (Claude Desktop, Cursor, others).** `bt2live mcp` serves the checks as MCP tools over stdio: `convergence`, `fill_gap`, `cost_gap`. Each returns the report and its `--json` result. It reads files on your machine and sends nothing to us; the only network calls are the public market-data downloads `fill_gap` and `cost_gap` make when you name a `venue`.

Claude Desktop (`claude_desktop_config.json`) or Cursor (`~/.cursor/mcp.json`, or `.cursor/mcp.json` in a project):

```json
{
  "mcpServers": {
    "backtest2live": {
      "command": "uvx",
      "args": ["--from", "backtest2live[data]", "bt2live", "mcp"]
    }
  }
}
```

With the package already installed, use `"command": "bt2live", "args": ["mcp"]`. Any other client that launches a stdio server works the same way. Pass absolute paths to your files in the tool arguments.

---

## `run`: backtest a strategy written against the published contract

The checks above read a backtest you already have. `run` gives you the backtest, for a strategy written against [`trading-engine-interface`](https://pypi.org/project/trading-engine-interface/), the same contract the Martian Mobile trading engine runs.

```bash
pip install 'backtest2live[run]'
bt2live run trading_engine_interface.examples.touch_bid_strategy --pair BTC-USDT --days 1
```

That runs the example installed with the contract. For your own strategy, name the package or module that registers it:

```bash
bt2live run my_strategy --pair BTC-USDT --from 2026-11-01 --to 2026-11-08
```

`my_strategy` is found in the current directory (or `--path`). It registers one class with `@register_strategy(config=YourConfig)`; the contract's README shows the smallest complete one. `run` builds the config from the pair and the limits, constructs the strategy once, and calls `decide()` at each candle close of the exchange you name with `--venue` (`okx` by default, or `binance`). `--set quantity=0.01` overrides a config field, `--export-orders orders.csv` writes every order and what happened to it in the order-log schema, so it goes straight into `fill-gap` and `cost-gap` (a `.json` path writes the engine's order shape instead), and `--verbose` shows why `decide()` returned no orders.

**How orders fill.** The simulator is one file, [`replay.py`](src/backtest2live/replay.py), and it is deliberately naive:

- The order book is one level each side, `--spread-bps` wide around the candle close, with the bid rounded down and the ask up to the pair's price tick on the venue (read from its public instrument list), so orders priced off the book are prices the venue accepts.
- A market order, or a limit that crosses the book, fills at once at the far touch plus `--slippage-bps`, and pays the taker fee.
- A limit or post-only order that does not cross rests. It fills in full, at its own price, on the first later candle whose low (buy) or high (sell) reaches it, and pays the maker fee.
- Stop orders, brackets, replaces and stop amendments are not simulated. The report counts them.
- The risk limits in the config are not enforced.

**What the result means.** A resting order has no queue in front of it and never fills in part. That is the optimistic end of the fill band, so the fill rate and the P&L are upper bounds. Fees default to 10 bps taker and 8 bps maker; set yours with `--taker-fee-bps` and `--maker-fee-bps`. The account starts with `--capital` in the quote asset and nothing else; P&L is the cash flow of the fills plus the open position at the last close.

It runs on your machine. The only network calls are the public candle downloads; nothing is sent to us. Exit code: 0 the backtest ran, 3 it did not.

---

## `register`: send the strategy you backtested to hosted paper

For a strategy that runs on our side on paper, in an isolated worker. You get a strategy id, the base URL and a key from us. The package is the one `run` loads. Install the `worker` extra, which adds the libraries the worker has (the strategy contract, numpy and pandas) at the worker's exact versions:

```bash
pip install 'backtest2live[worker]'
```

```bash
export MM_TARGETS_URL=... MM_TARGETS_STRATEGY=<your strategy id> MM_TARGETS_KEY=...
bt2live register my_strategy
```

```
Registered my_strategy for <your strategy id>
  digest    sha256:…
  strategy  MyStrategy
  files     7
  worker    Python 3.12.x · trading-engine-interface … · numpy … · pandas …
Load check passed. Your code is held in memory only and is gone when the worker stops.
```

- **It loads the package on your machine first,** exactly as `run` does, so every library the package imports must be installed here; that is what the `worker` extra is for. A package that does not import, registers no strategy, or registers several without `--strategy` fails here and nothing is sent.
- **What is sent:** the package's `.py` files and plain data files next to them (`.json .csv .txt .yaml .yml .toml`), and a manifest with the package name, the strategy class and the versions it was built with. `__pycache__`, `.pyc` and dot-files are left out. A compiled file, a symlink or any other file type stops the command and is named. Limits: 1 MiB zipped, 8 MiB unpacked, 500 files.
- **The digest** is the SHA-256 of the zip. The zip is deterministic: the same source built with the same Python, backtest2live and library versions gives the same digest (the manifest records those versions, so a build with other versions has another digest); `--dry-run` prints it without sending anything and needs no key.
- **The load check** is the worker importing the package and finding the strategy. Its line shows the worker's Python and library versions; a `note:` line follows for each library whose version differs on your machine. If the load check fails, the worker's error is printed and what was loaded before stays loaded.
- **The worker holds the code in memory only.** After the worker restarts, `bt2live register my_strategy --status` shows `loaded  no`, and you register again.

The key is read from the environment (`--key-env` names another variable) and is never printed. Exit code: 0 registered, 3 error or a failed load check; with `--status`, 0 loaded and 1 not loaded.

---

## `import`: your engine's export, as the order log the checks read

`fill-gap` and `cost-gap` read one order-log shape, whatever engine wrote the backtest. `bt2live import` writes it from each engine's own export:

```bash
bt2live import nautilus orders_report.csv -o orders.csv
bt2live import freqtrade backtest-result.json -o orders.csv --split   # one file per pair
```

| Engine | Pass this file | Feeds |
|---|---|---|
| `nautilus` | `trader.generate_orders_report().to_csv(...)` | fill-gap (limit orders, with fill flag and end time), cost-gap (market orders) |
| `lean` | the backtest's `<algorithm>-order-events.json` | fill-gap, cost-gap |
| `freqtrade` | a backtest result `.json` (unzipped), or an `orders` table CSV from a dry-run or live database | cost-gap; fill-gap from the orders CSV (canceled orders included) |
| `hummingbot` | `data/trades_<strategy>.csv` | cost-gap (fills only) |
| `vectorbt` | `pf.orders.records_readable.to_csv(...)` | cost-gap (fills at the given price) |
| `backtrader` | the `Transactions` analyzer, `get_analysis()` dumped to JSON, or as a CSV | cost-gap (fills only) |

A trade list holds fills only: every row is filled, so it feeds cost-gap and has nothing for fill-gap to re-run. The freqtrade orders export has no pair column; the pair is parsed from the dry-run order id. In dry-run, freqtrade's `filled` comes from its own simulator, so fill-gap compares that simulator with the queue proxy. `--symbol` keeps one instrument; `--split` writes one file per instrument, because the checks run one `--pair` at a time.

**Order-log schema** (`backtest2live.orders/1`), one row per order:

| Column | Meaning |
|---|---|
| `order_id`, `symbol` | the engine's id and instrument name |
| `ts` | arrival time, epoch ms UTC |
| `side`, `type` | `buy`/`sell`, `market`/`limit` |
| `price` | the limit (blank for market orders) |
| `size`, `fill_qty` | order size and the size the backtest filled, base units |
| `filled` | 1 if the backtest filled any of it |
| `fill_price` | average price the backtest booked |
| `end_ts` | end of the order's life (fill, cancel, expiry), epoch ms |
| `pnl` | P&L the backtest booked on the order, when the engine reports it |

fill-gap skips the market rows and cost-gap the resting ones, so one file serves both. Any CSV with these columns works, whatever wrote it.

**Results schema** (what `convergence` reads): one row per variant, an id column (`variant_id`), one column per swept parameter, metric columns with `_is`/`_oos` suffixes for in-sample and out-of-sample (`sharpe_is`, `sharpe_oos`), and a sample count (`n_trades`). See [`convergence`](#convergence-has-your-variant-sweep-converged) below.

---

## `fill-gap`: do your backtest's passive fills survive a queue?

A backtest that fills a resting order whenever price touches it counts fills a live order would never get: the order sits behind the queue already displayed at that price. `fill-gap` re-runs each resting order in your order log against top-of-book and trade prints, and grants a fill only when:

- the volume printed at exactly your price, after you joined, covers the queue ahead of you plus your own size, or
- a trade prints through your price, which means the level was cleared.

```bash
bt2live fill-gap examples/orders_btcusdt_2024-03-30.csv --venue binance-um --pair BTCUSDT
```

```
## Verdict: OVERSTATED

**Your backtest fills 95.2% of its resting orders; the queue proxy fills 66.2%.
30.4% of the counted fills (834 of 2,740) are not granted on this data.**
```

The report continues with fill rates by rule, median time to fill, misses by volatility tercile and by UTC hour, and P&L on missed fills if your log has a `pnl` column. `--json` gives the same result machine-readable. Exit code: `0` CONSISTENT, `1` OVERSTATED (more than `--tolerance`, default 10%, of your fills not granted), `3` error.

### Your order log

CSV, one row per order. Column names are matched case-insensitively:

| Role | Accepted names | Required |
|------|----------------|----------|
| time | `ts`, `timestamp`, `time`, `datetime`, `created_at` | yes (epoch s/ms/µs/ns or ISO-8601, UTC) |
| side | `side` (`buy`/`sell`) | yes |
| price | `price`, `px`, `limit_price` | yes |
| size | `size`, `qty`, `quantity`, `amount` | yes (base units) |
| backtest's fill | `filled` (true/false, 1/0) or `fill_qty` | no: without it, the touch rule is the baseline |
| end of life | `end_ts`, `cancel_ts`, `expire_ts` | no: default `--max-rest 60` seconds |
| P&L | `pnl` | no |
| id | `order_id` | no |

Orders marketable at arrival are taker orders: `fill-gap` skips them and `cost-gap` prices them. `--latency-ms` delays every order's arrival at the book.

### Market data

| Source | Flag | Covers | Size |
|---|---|---|---|
| Binance USDT-M futures public archive | `--venue binance-um --pair BTCUSDT` | `bookTicker` + `aggTrades`, up to **2024-03-30** (Binance stopped publishing top-of-book after that) | ~100 MB/day |
| Bybit perpetuals public archive | `--venue bybit-linear --pair BTCUSDT` (or `bybit-inverse`) | L2 order book (snapshot + deltas, replayed to top-of-book) + trades, **2023 to yesterday** | 75–215 MB/day book, ~50 MB/day trades |
| Your own L2 day file | `--l2 FILE [FILE …]` | an unpacked OKX historical-data portal `books` file (newline JSON, snapshot then updates), a Bybit `ob*.data(.zip)` file, or a sampled-snapshot CSV `timestamp,bids,asks` with JSON level lists; any date | — |
| Your own top-of-book | `--book l1.csv` | `ts, bid_px, bid_qty, ask_px, ask_qty`, every change of the best bid/ask; any venue, any date | — |

Downloads are cached under `~/.cache/backtest2live` (`BT2LIVE_CACHE` overrides); Binance files are checked against the published SHA-256. A downloaded day's L2 replay is cached next to it, so it is replayed once (about 10 s for a Bybit BTCUSDT day); files passed with `--l2` are replayed on each run. `fill-gap` also needs trades: `--venue` fetches them; with `--book`/`--l2` pass `--trades trades.csv` (`ts, price, qty` plus `is_buyer_maker`, true when a seller hit the bid, or the taker's `side`; OKX and Bybit trade exports work as is). If your network blocks the archive hosts, download the same Bybit files by hand and pass them as they are: the `ob*.data.zip` files with `--l2`, the `.csv.gz` trades with `--trades`. The tick is read from the market data, per day with `--venue`, so a venue's tick change inside the window is followed; `--tick` overrides it.

### What the proxy cannot see

The touch rule is an upper bound: a resting order fills only if something trades at or through its price. The proxy is an estimate below it. Hidden size, your latency and your own impact make it too generous. Cancels ahead of you, and a queue position read from the size shown when the price reached you, make it too strict. How that nets out depends on venue, size and regime. Only your own live fills settle it; [Martian Mobile](https://martianmobile.com/fill-autopsy?utm_source=github&utm_medium=readme&utm_campaign=fill-gap) runs that check against live fills.

---

## `cost-gap`: what would your taker orders have paid?

A bar-based backtest fills every order at a bar price: the close, the open, or the mid. A real market order crosses the spread, eats whatever is displayed at the touch, and arrives some milliseconds after the book you saw. `cost-gap` re-prices each market order, and each limit that crosses the spread, against top-of-book at its arrival time and reports the cost against the price the backtest booked.

```bash
bt2live cost-gap examples/market_orders_btcusdt_2024-03-30.csv --venue binance-um --pair BTCUSDT
```

```
## Verdict: REPORTED

**Your backtest's 1,435 taker orders would have paid +0.01 bps on average
(+0.01 bps median) against the price it booked.**
```

That example is a toy momentum strategy sending 0.1 BTC market orders every minute and booking the mid. On BTCUSDT perpetuals the half-spread is under 0.01 bps and the touch absorbs 0.1 BTC, so the mid-fill assumption holds there, and the report says so. The check bites on thinner pairs, larger sizes and slower paths: the latency table (0 / 5 / 20 / 100 ms) shows the slope, and the by-volatility table shows where it concentrates. With a `pnl` column the verdict is **OVERSTATED** when the cost removes more than `--tolerance` (default 25%) of the backtest's P&L; without one it is **REPORTED**. Exit code: `0` CONSISTENT or REPORTED, `1` OVERSTATED, `3` error.

### Your order log

Same columns as `fill-gap`, with three additions: `type` (`market`/`limit`), `price` for limits (a limit that crosses the touch is priced as a taker and capped at its limit; one that rests is counted and left to `fill-gap`), and `fill_price`, the price the backtest booked (without it, the mid at arrival is the baseline). A log with no `price` column is all market orders. A log with a `price` column but no `type` and no `fill_price` is read as a bar backtest's export: the price is the booked fill, every order is a market order, and the run says so.

### What the book can and cannot see

With an L2 source (`--venue bybit-linear` / `bybit-inverse`, or `--l2`), size beyond the touch walks the real levels: the 20 best per side as they stood at the last top-of-book change before the order arrived, then one tick worse per the deepest level's size past them. With top-of-book only (`--venue binance-um`, `--book`), nothing behind the touch is visible: size beyond it is priced one tick worse per displayed-size slice, the least impact consistent with the feed, so the cost is a floor, not a measurement. The report says which it used. Hidden size and other orders arriving with yours are invisible either way; only your own live fills settle it.

---

## `convergence`: has your variant sweep converged?

Given one row per variant (parameters + metrics), it measures:

- **Top-K dispersion** — are the best variants clustered, or is one a lucky outlier?
- **IS↔OOS rank stability** — does the in-sample ordering survive out-of-sample? (Spearman)
- **Parameter-space structure** — do winners sit on a plateau, or are they isolated points (overfit)? Is the best variant pinned to the edge of the swept range?
- **Sample sufficiency** — are any top variants below a trade-count floor?
- **Selection bias** — when the metric is a Sharpe and the return count is known: the **deflated Sharpe** (Bailey & López de Prado), the probability the winner beats the best Sharpe that the same number of skill-less trials would show. With fold columns (`sharpe_is_1`, `sharpe_oos_1`, `sharpe_is_2`, …) also the **probability of backtest overfitting**: how often each fold's in-sample winner lands at or below the out-of-sample median. A miss turns CONVERGED into ITERATE, never KILL: at 0.95 the deflated Sharpe is strict on short samples. Correlated variants are fewer independent trials than rows; pass `--trials` with an effective count.

…then returns a verdict:

| Verdict | Meaning |
|---------|---------|
| **CONVERGED** | Tight, OOS-stable, plateau region. Ship the representative variant. |
| **ITERATE** | Some criteria unmet (edge peak, weak stability, high dispersion). Suggested next sweep included. |
| **KILL** | No stable edge — IS doesn't survive OOS, or best ≈ median. Abandon or rethink. |

---

### Usage

```bash
bt2live convergence examples/results_converged.csv --metric sharpe_oos
bt2live convergence examples/results_converged.csv --json    # machine-readable verdict
python -m backtest2live convergence results.csv              # same, without the script shim
```

Exit code encodes the verdict: `0` CONVERGED · `1` ITERATE · `2` KILL · `3` error (bad input or usage), so a CI job can gate on it.

### Input format

A CSV with one row per variant:

```
variant_id, lookback, threshold, sharpe_is, sharpe_oos, n_trades
v001, 20, 0.5, 1.82, 1.61, 412
v002, 25, 0.5, 1.85, 1.58, 401
...
```

Pass every metric your engine exports: [`examples/results_multimetric.csv`](examples/results_multimetric.csv) has 3 parameters and 11 metrics (`sharpe_is`/`sharpe_oos`, `sortino_oos`, `calmar_oos`, `max_drawdown`, `volatility`, `win_rate`, `profit_factor`, `avg_trade_bps`, `turnover`, `t_stat`) plus `n_trades`. Parameters and metrics are told apart by **cardinality** first: a swept parameter repeats a few grid values (or, in a 1-D sweep, sits on an even step), a metric is near-unique per variant. The column name only breaks ties, matched as whole words, so `window` is a parameter even though it contains `win`. `--describe` prints each column's role and the reason, without running the analysis:

```bash
bt2live convergence examples/results_multimetric.csv --describe
```

IS/OOS pairs are detected by suffix (`_is`/`_oos`, `_in`/`_out`, `_train`/`_test`). For Parquet/SQLite, export to CSV first.

### Flags

| Flag | Default | Purpose |
|------|---------|---------|
| `--metric` | auto | Ranking metric column |
| `--top-k` | 5 | Top variants to assess |
| `--dispersion-threshold` | 0.05 | Max relative dispersion for CONVERGED |
| `--min-samples` | 200 | Sample floor per variant |
| `--rank-threshold` | 0.6 | Min IS/OOS Spearman for CONVERGED |
| `--lower-is-better` / `--higher-is-better` | auto | Metric direction override |
| `--id-column` / `--sample-column` | auto | Column-role overrides |
| `--describe` | off | Print each column's inferred role and exit (no verdict) |
| `--n-obs` | column | Returns behind each Sharpe, for the deflated Sharpe (else a `n_obs` / `n_days` / `n_periods` column) |
| `--trials` | variants | Effective number of independent trials for the deflated Sharpe |
| `--periods-per-year` | 365 | How the Sharpe is annualized (252 for equities, 1 if per period) |
| `--dsr-threshold` / `--pbo-threshold` | 0.95 / 0.5 | Selection-bias bars for CONVERGED |
| `--save` | off | Also write `iteration_check_<timestamp>.md` in the current directory |
| `--json` | off | Print the verdict and numbers as JSON instead of Markdown |

---

### Example output

```
# Iteration Check | results_converged.csv | 2026-06-06

## Verdict: CONVERGED

**Top-5 cluster tightly (1.7% dispersion) on a parameter plateau, OOS-stable (ρ=0.99) — ship `v10`.**

## Convergence Analysis
| Metric             | Top-K Mean | Top-K Std | Dispersion | Threshold |
|--------------------|-----------|-----------|------------|-----------|
| sharpe_oos (rank)  | 1.58      | 0.03      | 1.7%       | < 5% ✓    |
| sharpe_is          | 1.82      | 0.02      | 1.3%       | < 5% ✓    |

IS→OOS rank stability (Spearman): 0.99 (threshold > 0.60 ✓)

## Parameter-Space Check
- lookback: top-K at [20, 25, 30] — contiguous
- threshold: top-K at [0.5, 0.6] — contiguous
[x] Plateau region — robust, safe to deploy
```

---

## `preflight`: every check in one report

```bash
bt2live preflight --results sweep.csv --orders orders.csv --venue bybit-linear --pair BTCUSDT --out preflight
```

Runs `convergence` on `--results` and `fill-gap` + `cost-gap` on `--orders` (same market-data flags), then writes one report in four sections, the shape of a live desk's review gate: **out-of-sample**, **execution realism**, **capacity**, **risk**. Each is marked pass / warn / fail / not run, says why a check did not run, and states what a local check on public data cannot see. Capacity and risk have no check yet and always read *not run*. A log without a `type` column holds one kind of order, so only one of fill-gap (it has a fill flag or end time) and cost-gap runs on it; add `type` (market/limit) to run both. `--out preflight` writes `preflight.md` and `preflight.json`. Exit code: `0` every check that ran passed, `1` a warning (ITERATE, or cost-gap without P&L), `2` a failure, `3` error or no check ran.

---

## `tearsheet`: one sheet, labelled with where its numbers came from

Tear sheets are commodity; what they rarely say is where the numbers came from. Every `bt2live tearsheet` prints its provenance in the header, and the flag is required:

```bash
bt2live tearsheet equity.csv --provenance backtest --assumption "limit fills at touch" --check fill-gap.json --out sheet
bt2live tearsheet my_bybit_history.csv --provenance self-reported --venue Bybit --capital 10000
```

| `--provenance` | Header |
|---|---|
| `backtest` | Backtest — simulated fills, assumptions listed below |
| `self-reported` | Live, self-reported — read from `<venue>` trade history; account and period chosen by the user |

A third level, a live pilot recorded by Martian Mobile on its own infrastructure, is generated there with a verification link; this tool never writes it.

Input is an equity curve (`ts`, `equity`) or an order log with a `pnl` column plus `--capital` (equity is then capital plus realized P&L; open positions are not marked). The sheet has total return, CAGR, annualized volatility and Sharpe (from daily closes, shown from 30 days of returns), max drawdown and the longest time under water, MAR, the worst day / 7 / 30 days, and monthly returns; from an order log also profit factor, turnover, fees (with a `fee` column) and time in market. `--assumption` lists the fill model and costs, and `--check` cites a `bt2live … --json` result (fill-gap, cost-gap, convergence) with its verdict. `--out sheet` writes `sheet.html` (print it to PDF from the browser) and `sheet.json`; the footer carries the SHA-256 of the JSON without its hash field, so a reader can check the numbers were not edited. Nothing leaves your machine.

---

## `targets validate`: check a target-position message before you send it

A strategy can run on its own server and send the book it wants to hold to a paper ledger: a full snapshot of signed targets per symbol, with reduce-only stops per lot. The message format is the `targets/v1` contract in [`trading-engine-interface`](https://pypi.org/project/trading-engine-interface/). `validate` runs the receiver's checks on your machine, with the same error codes and field paths, so you can build and test your sender before anything is connected.

```bash
pip install 'backtest2live[targets]'
bt2live targets validate examples/targets_message.json
bt2live targets validate today.json --previous yesterday.json --max-gross 5 --json
```

Checked: the schema, `position_count`, duplicate symbols and stop ids, gross against your limit, stops that add up to more than their target, stop caps and, with `--previous`, the revision rules and which symbols a revision would trade (one that changes only stops trades nothing: see rule 4 in [docs/targets-v1.md](docs/targets-v1.md#rules)). Not checked, because they need live venue data or the book: symbol status, exclusions, minimum trade sizes and fired stops. On paper, pricing reports symbol status, minimum trades and fired stops as `issues` in `record` and `since_last_message.issues` in `state`, not in the reply. Exit code: 0 passes, 1 would be rejected, 3 error. Nothing is sent anywhere.

## `targets replay`: price your message history with the paper ledger

Before a strategy goes to paper, check that the paper ledger reproduces your own backtest. Have your engine write one `targets/v1` message per historical rebalance, one per line (JSON Lines), with `sent_at` set to when you would have sent it. Then:

```bash
bt2live targets replay messages.jsonl --compare my_daily_returns.csv --out replay/
bt2live targets replay examples/targets_history.jsonl      # a 7-day example history
```

`replay` downloads what it needs from [data.binance.vision](https://data.binance.vision) on your machine and caches it: 1-minute trade and mark-price klines and funding rates. Your code and data stay with you. It runs the ledger the paper service runs, at the same version:

- each message trades at the open of the first 1-minute bar that starts after its `sent_at` (on paper, after our receipt time); `weight` targets convert with the book's equity and that price; a symbol held before and missing from a message is closed;
- stops are reduce-only, trigger on the 1-minute mark-price high or low, fill at the worse of the trigger and the bar's open, and stay spent;
- funding is paid on the position held at each funding time; a contract whose data stops is closed at its last mark;
- costs are versioned settings: 5 bp taker, and slippage by liquidity (half-spread 1 / 3 / 8 bp for prior-day quote volume above 500M / 100M / below, plus a square-root impact term). `--taker-bps`, `--slippage none` and `--equity` change them;
- venue rules, off by default: `--exchange-info exchangeInfo.json` (saved from `https://fapi.binance.com/fapi/v1/exchangeInfo`) rounds each quantity down to the contract's step and applies its minimum notional, and `--min-notional 5` sets a minimum for contracts not listed there. An order below the minimum is skipped (`BELOW_MIN_NOTIONAL`) unless it reduces the position, and a remainder below the minimum is closed. Targets are absolute, so a skipped change carries into the next message that changes that target or starts a new `as_of`. Use them with your real account size in `--equity` to see what a small account would actually trade.

Finished months are downloaded once per contract as monthly files and split into per-day files in the cache, so memory stays flat on long replays. If the archive has no data for any contract on a day in the last two days (not published yet), the replay ends the day before and says so, rather than treating the book as delisted. Contracts with non-ASCII names (for example `牛来USDT`) download like any other.

`--compare` takes a CSV with a date column and a `return` column (daily, as a fraction) or an `equity` column. The report gives daily correlation, tracking error, both cumulative returns and the gap split into fees, slippage, funding and a residual (fill timing, sizing, stops and anything your simulator does differently). Verdict: **REPRODUCED** when correlation is at least 0.95 and the gap is under 10% of your cumulative return, **CLOSE** up to 25%, **DIVERGENT** beyond. It is advisory: it says whether the mechanics line up, not whether the strategy is good. `--out` writes `fills.csv`, `stops.csv`, `funding.csv`, `equity.csv`, `issues.csv` and `report.json`. Exit code: 0 REPRODUCED or no comparison, 1 CLOSE, 2 DIVERGENT, 3 error.

The ledger is `backtest2live.targets.ledger`: standard library only, no clock and no network, driven by the bars you pass in. With the targets extra installed, each message is also checked with the receiver's checks, and lines it would reject are reported and skipped.

### Sending to paper

**The current contract, replies, limits, error codes and connection test are in [docs/targets-v1.md](docs/targets-v1.md).** The paper API serves `targets`, `commands`, `state` and `record`; books are priced every 15 minutes.

The paper API is plain HTTPS REST; `TargetsClient` wraps it with the local checks, auth, retries and idempotent resends, and the CLI sits on top:

```python
from backtest2live.targets import TargetsClient

client = TargetsClient(base_url, key=os.environ["MM_TARGETS_KEY"], strategy_id="my-strategy")
reply = client.send(message)    # checks locally, POSTs, retries on network errors and 5xx
state = client.state()          # positions, live stops, fills and stops fired since your last message
client.command("flatten")       # or pause / resume
```

```bash
export MM_TARGETS_URL=... MM_TARGETS_STRATEGY=my-strategy MM_TARGETS_KEY=...
bt2live targets send today.json     # exit 0 accepted, 1 rejected
bt2live targets state
bt2live targets command flatten
```

Resending is safe: the same `as_of`, `revision` and body is one message, and a command keeps its `command_id` across retries.

Not writing Python? Call the REST API directly; `bt2live targets schema` prints the JSON Schemas of the message, the book command and the reply.

## Limitations

- **`run` is not a full backtester.** It is a naive candle replay for strategies written against the published contract; it has no queue, no partial fills and no stop orders.
- **Not a live monitor.** These are pre-live checks; live trading runs on the engine, with its own rails.
- **Metric-agnostic, not metric-smart.** It checks dispersion of whatever metric you point at; it doesn't know whether that metric is the right one.
- **Convergence ≠ profit.** Convergent variants can converge on losing strategies. The verdict reports convergence, not edge.

---

Built by [Martian Mobile](https://martianmobile.com). MIT licensed — see [LICENSE](LICENSE).
