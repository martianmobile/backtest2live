# Sending target positions: `targets/v1`

> **Current as of 2026-12-21**, for `trading-engine-interface` 0.57.1 and `backtest2live` 0.15.0. This page replaces any earlier "v1 draft" document. Where they differ, this page is right.

Your strategy runs on your own server. You send the book you want to hold, and we keep a paper book on Binance USDⓈ-M perpetuals from your messages. Your code and signals stay with you.

## What is served today

| Route | Served |
|---|---|
| `POST {base}/v1/strategies/{strategy_id}/targets` | **Yes.** Checks, stores and answers a target message |
| `POST {base}/v1/strategies/{strategy_id}/commands` | **Yes.** `flatten`, `pause`, `resume` |
| `GET {base}/v1/strategies/{strategy_id}/state` | **Yes.** Positions, live stops, and the fills, stop events and warnings since your last target message |
| `GET {base}/v1/strategies/{strategy_id}/record` | **Yes.** Every message, fill, stop event, funding payment and warning, and daily equity |

## Pricing

We price every book a minute after each quarter hour. `priced_through` in `state` and `record` is the time the last good pass priced up to (`null` before the first one). It is normally no more than about 16 minutes old; a slow or failed pass leaves it older. A pass replays your book from its first message with the `backtest2live` ledger at the version above, so you can check the final days yourself. Run `bt2live targets replay` on your accepted messages and commands, in the order we received them, with each `sent_at` replaced by the `received_at` of our reply, `--equity` set to `starting_equity` and `--end` set to `final_through`. Leave out messages whose `executes_at` is after that day. Funding for the current month comes from the Binance API, not the archive: if your machine cannot reach it, the replay says so and leaves that funding out. A fill depends only on our receipt time and public prices, so for a final day, when a pass runs changes how fresh the result is, never what it is.

- **Final and provisional.** Days the Binance public archive (data.binance.vision) has published are priced from it and marked `"final": true` in `record.daily`. The archive publishes a day several hours after it ends, so the last day or two are priced from the public API and marked provisional until a later pass prices them from the archive. `final_through` is the last day of an unbroken final run. If funding data is missing, no day is marked final until a later pass has it; `notes` says which.
- **Fill bar.** A message trades at the open of the first 1-minute bar after we receive it. A pass prices it once that bar has closed, so it shows in `state` on the next pass after it.
- **A failed pass** leaves the last good result in place; `last_failure` says when and why.
- **Test books** carry `"test": true` in `state` and `record`, and never appear in a record we send or in a comparison between books.

Both bodies are JSON objects without a top-level `status` key. Times are UTC, ISO 8601.

`{base}` is the URL we give you, ending in `/api/runner`. You also get one key per book.

## Two books: test first

You get two books, each with its own `strategy_id` and its own key: a **test book** and your **real book**.

- Messages cannot be edited or removed once stored, and every stored message in the real book becomes part of your record. So you prove your connection and your messages in the test book first.
- The test book runs the same checks, limits and code as the real book, and gives the same replies.
- You get the test book's key first. The real book's key comes only after you pass the connection test below.
- A key reaches its own book only. Using it on the other book returns 403.

## Connection test

Send these to the **test book**. All must pass before you get the real book's key.

| Send | Expected |
|---|---|
| A normal message | 200, `status: accepted` |
| The same message again (a new `sent_at` is fine) | 200 with the **same** reply: same `message_id`, `received_at` and `executes_at`. Stored once |
| A higher `revision` for the same `as_of` | 200, a new `message_id` |
| A message with a deliberate error, for example `position_count` one too high | 422 with every error listed and its path. Nothing changes |
| One full rehearsal from your own scheduler, at your agreed time | 200, inside the agreed send window |

With the client:

```bash
pip install 'backtest2live[targets]'          # Python 3.12+
export MM_TARGETS_URL=<base URL> MM_TARGETS_STRATEGY=<test strategy_id> MM_TARGETS_KEY=<test key>
bt2live targets validate today.json            # offline, same checks as the receiver
bt2live targets send today.json                # exit 0 accepted, 1 rejected
bt2live targets send today.json                # resend: the same reply
```

`bt2live targets send` checks the message before sending, so it will not send the deliberate error. Send that one with `bt2live targets send --no-check`, with `curl`, or with `TargetsClient(..., check=False)`. The reply's `body_sha256` is the SHA-256 of the exact bytes we stored; compare it with your own hash of what you sent.

## Request

- HTTPS, `Content-Type: application/json`, `Authorization: Bearer <key>`.
- The body is stored byte for byte as received.
- `strategy_id` in the path, in the body and on the key must all match.

### Target message

A full snapshot of the book you want, not a list of changes.

```json
{
  "schema": "targets/v1",
  "strategy_id": "my-strategy-test",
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
     "stops": [
       {"stop_id": "lot-a", "side": "buy", "size": "0.007", "trigger_price": "1.84"},
       {"stop_id": "lot-b", "side": "buy", "size": "0.005", "trigger_price": "2.10"}
     ]}
  ]
}
```

| Field | Required | Meaning |
|---|---|---|
| `schema` | yes | Always `targets/v1` |
| `strategy_id` | yes | Your book's id. Letters, digits and `._:-`, up to 64 characters, starting with a letter or digit |
| `venue` | yes | `binance-usdm` |
| `as_of` | yes | The trading day the message is for, `YYYY-MM-DD`. At most one day after our receipt date |
| `revision` | yes | 1 or more. A higher revision for the same `as_of` replaces the earlier one |
| `sent_at` | yes | Your clock, ISO 8601. Stored, never used for pricing |
| `config_version` | yes | Your name for the strategy configuration, same character rules as `strategy_id`. A change starts a new segment of the record |
| `unit` | no | `weight` (default) or `qty`, for every `target` and stop `size` in the message |
| `position_count` | yes | Must equal the number of entries in `positions`, so a cut-off message is refused |
| `positions` | yes | One entry per symbol; may be empty |
| `positions[].symbol` | yes | The Binance contract name exactly as listed, for example `ETHUSDT`, `1000SHIBUSDT` |
| `positions[].target` | yes | Signed position after netting; negative is short. `weight`: notional / book equity, leverage included, so `0.040` is a long worth 4% of equity. `qty`: base units. Send it as a string to keep it exact |
| `positions[].stops` | no | Reduce-only stop-market orders for that symbol, one per lot |
| `stops[].stop_id` | yes | Your name for the lot, same character rules as `strategy_id`. Keep it the same while the lot is open; unique within a message |
| `stops[].side` | yes | The side the stop trades: `buy` reduces a short, `sell` reduces a long |
| `stops[].trigger_price` | yes | Above 0 |
| `stops[].trigger` | no | `mark` (the only value) |
| `stops[].size` or `stops[].qty` | exactly one | `size` in the message's unit, converted to a quantity once, at the bar the stop is first placed; or `qty` in base units |

Any field not listed here is refused.

### Book command

```json
{"command_id": "3f2b8c1e-...", "strategy_id": "my-strategy-test", "command": "flatten", "sent_at": "2026-12-08T09:00:00Z"}
```

| Command | Effect |
|---|---|
| `flatten` | Close every position and cancel every stop. Your next target message applies normally |
| `pause` | Keep accepting and storing target messages without trading them. Positions and stops stay live |
| `resume` | Trade your latest accepted target message by rule 4. If the book already traded it, nothing changes, unless you flattened since: then it opens again |

`command_id` makes a command idempotent: keep it across retries. It follows the same character rules as `strategy_id`; a UUID fits. To close one symbol or move a stop, send a new revision of the target message.

## Rules

1. **Full snapshot.** A symbol held before and missing from the new message is closed.
2. **No message, no change.** Positions and stops stay as they are.
3. **A refused message changes nothing.** You get every error with its path.
4. **Revisions.** For one `as_of`, each new message needs a higher `revision`. Once a message for a later `as_of` is accepted, an earlier `as_of` cannot be revised. A message for a new `as_of` re-sizes every symbol with the book's equity and the price at its fill bar. A revision trades only the symbols whose `target` changed from the last message the book traded (messages stored while paused do not count), plus any whose current `target` has not traded yet because there was no price. One that changes only stops trades nothing. Price drift or a fired stop does not re-size an unchanged target. A stop `size` added or changed in a revision converts at that revision's price and equity, so after a price move it can cover more or less than a position whose `target` did not change; to cover an exact amount, send the stop as `qty`. After a `flatten`, your next message sizes every symbol again.
5. **Resending is safe.** The same `strategy_id`, `as_of` and `revision` with the same body (ignoring `sent_at`) is one message: you get the first reply again, even after a newer revision. The same `strategy_id`, `as_of` and `revision` with a different body is refused (409). Commands work the same way by `command_id`.
6. **Our clock prices the message.** Receipt time is taken when the whole body has arrived. The message trades at the open of the first 1-minute bar that starts after it (received 00:12:30, trades at 00:13:00; received 00:10:00, trades at 00:11:00). `sent_at` never changes a number.
7. **While paused,** target messages are stored with `executes_at: null`.
8. **Stops** trigger on the 1-minute mark-price high or low and fill at the worse of the trigger and the bar's open. A stop never trades more than the position on its side, and a stop that cannot reduce the position (a buy stop on a net long) stays inactive. A fired stop is spent: sending its `stop_id` again does not re-arm it, so use a new `stop_id` for a new lot. Each message replaces the symbol's stop set; a stop missing from it is cancelled.
9. **Symbol problems** (unknown, not trading, excluded, a change below the minimum trade) skip that symbol with a warning; the rest of the message trades.

`bt2live targets replay` runs the ledger that prices the book, with the same costs. The paper book applies no quantity step or minimum notional, so leave out `--exchange-info` and `--min-notional` when you compare: see [the README](../README.md#targets-replay-price-your-message-history-with-the-paper-ledger).

## Limits

Defaults of the contract. Your book's limits are agreed with you and are these unless we say otherwise.

| Limit | Default | When exceeded |
|---|---|---|
| Gross, sum of \|target\| in `weight` mode | 5 (5 times equity) | 422 `GROSS_LIMIT_EXCEEDED` |
| Revisions per `as_of` | 24 | 422 `TOO_MANY_REVISIONS`. The limit is on the revision number, so skipped numbers count |
| Stops per symbol | 50 | 422 `TOO_MANY_STOPS` |
| Stops per message | 2,000 | 422 `TOO_MANY_STOPS` |
| Minimum trade, change in weight | 0.0005 | That symbol is skipped with a warning; closing always trades |
| Values in one message (every number, string, list and object) | 20,000 | 422 `SCHEMA_INVALID` |
| Length of one `target` | 100 characters | 422 `SCHEMA_INVALID` |
| Body size | 1 MiB | 413 |
| Requests per key | 30 a minute, 4 at once | 429 with `Retry-After` |

The size and rate limits only stop runaway senders: a daily rebalance with revisions is far below them. The gross limit is not checked in `qty` mode.

## Replies

Every 200, 409 and 422 has this body (`TargetReply`):

```json
{
  "status": "accepted",
  "message_id": "6c1f...",
  "body_sha256": "9e3a...",
  "received_at": "2026-12-08T00:12:30.481210Z",
  "executes_at": "2026-12-08T00:13:00Z",
  "errors": [],
  "warnings": []
}
```

| Field | Meaning |
|---|---|
| `status` | `accepted` or `rejected` |
| `message_id` | Our id for the stored message. Only on `accepted` |
| `body_sha256` | SHA-256 of the exact bytes we received |
| `received_at` | Our receipt time |
| `executes_at` | Open of the bar it trades on; `null` while paused, for `pause`, and on `rejected` |
| `errors` | `{code, path, detail}` for each reason it was refused, `path` like `positions[3].stops[0].size` (empty for the whole message) |
| `warnings` | Same shape; the message was still accepted |

At most 100 errors or warnings are listed; a 101st entry then gives the total. `path` and `detail` are cut at 200 characters.

| HTTP | Meaning | Retry? |
|---|---|---|
| 200 | `accepted`, or the stored reply to a resend | No |
| 409 | `rejected`, and every error is `REVISION_CONFLICT` or `REVISION_NOT_INCREASING` | No: fix the revision |
| 422 | `rejected` for anything else. Nothing changed | No: fix the message |
| 401 | No key, or a key we do not know | No |
| 403 | `this key is for another strategy` (another book, whether or not it exists), or `this endpoint requires a runner key` | No |
| 413 | Body over the size limit | No |
| 429 | Too many requests | Yes, after `Retry-After` |
| 502 | The book service could not be reached | Yes, resend the same message |
| 503 | Temporarily unavailable | Yes, after `Retry-After` if given |
| 504 | No answer within 30 seconds | Yes, resend the same message |

Resending after a 5xx is always safe: either nothing was stored, or the resend gets the stored reply.

The 401, 403, 413, 429 and 5xx bodies are `{"detail": "..."}`, not a `TargetReply`.

`TargetsClient` already retries 429 and 5xx and never 4xx.

### Error codes (the message is refused)

| Code | Cause |
|---|---|
| `SCHEMA_INVALID` | Not JSON, a missing or unknown field, a bad value, the wrong `venue`, an `as_of` more than a day ahead, or a size limit above |
| `STRATEGY_MISMATCH` | `strategy_id` in the body is not the key's book |
| `COUNT_MISMATCH` | `position_count` differs from the number of positions |
| `DUPLICATE_SYMBOL` | A symbol appears twice |
| `DUPLICATE_STOP_ID` | A `stop_id` appears twice in the message |
| `REVISION_CONFLICT` | Same `as_of` and `revision` with a different body, an `as_of` earlier than one already accepted, or a reused `command_id` (409) |
| `REVISION_NOT_INCREASING` | A revision below the one already accepted for that `as_of` (409) |
| `TOO_MANY_REVISIONS` | Revision above the daily limit |
| `GROSS_LIMIT_EXCEEDED` | Gross above the limit |
| `STOP_EXCEEDS_TARGET` | Reducing stops given as `size` add up to more than the target |
| `TOO_MANY_STOPS` | More stops than the limit, per symbol or per message |

### Warning codes (the message is accepted)

| Code | Cause | Where it appears |
|---|---|---|
| `STOP_INACTIVE_WRONG_SIDE` | The stop cannot reduce the target (a buy stop on a long, or any stop on a target of 0); it stays inactive | The reply, and `since_last_message.issues` in `state`, `issues` in `record` |
| `SYMBOL_UNKNOWN` | Not a listed contract | Not returned yet: an unlisted symbol has no price, so it shows as `SYMBOL_NOT_TRADING`. If no symbol in your book has prices for today or one of the two days before it, the pass fails instead and `last_failure` says so |
| `SYMBOL_NOT_TRADING` | Halted, delisted or not trading | `since_last_message.issues` in `state`, `issues` in `record` |
| `SYMBOL_EXCLUDED` | Excluded from your book by agreement | Not returned yet: no book has exclusions |
| `BELOW_MIN_TRADE` | The change is below the minimum trade | `since_last_message.issues` in `state`, `issues` in `record` |
| `STOP_ALREADY_FIRED` | The `stop_id` already fired and is spent | `since_last_message.issues` in `state`, `issues` in `record` |

Warnings that need prices or the book's positions come from pricing, not from the reply: read them in `issues` of `record`, or in `since_last_message.issues` of `state` for those since your last target message. Pricing can also report `NO_DATA` (no market data for a held symbol; it is kept), `NO_DATA_SETTLED` (no archive data on a day, so the position was closed at the last mark, as for a delisting) and `STOP_THROUGH_TRIGGER` (a stop already through its trigger when placed is not placed).

## Not writing Python?

Call the REST API directly. `bt2live targets schema` prints the JSON Schemas of the target message, the book command and the reply. The models and checks are `trading_engine_interface.targets` in [`trading-engine-interface`](https://pypi.org/project/trading-engine-interface/); the receiver runs the same `check_message`.

## Changes from the v1 draft

- `config_version` is required in every target message.
- A command needs `strategy_id` in its body.
- Error codes `DUPLICATE_STOP_ID` and `TOO_MANY_STOPS` were added; the minimum-trade warning is `BELOW_MIN_TRADE`.
- Stops may give `qty` instead of `size`.
- `state` and `record` are served, from pricing every 15 minutes.
- An IP allow-list is not offered yet.
