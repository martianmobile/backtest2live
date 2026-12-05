# Roadmap

`backtest2live` takes a strategy from backtest to live on one contract, [`trading-engine-interface`](https://pypi.org/project/trading-engine-interface/), and checks on the way where the backtest flatters it. It grows by adding steps on that path: each is a `bt2live` subcommand, an importable module, and where it fits, an MCP tool and a Claude Code skill.

Tracking: [milestones](https://github.com/martianmobile/backtest2live/milestones). Order within a milestone follows the `priority:` labels.

## Shipped

| Step | Command | Since |
|---|---|---|
| Backtest a contract strategy locally (candle replay, optimistic fills) | `run` — [#15](https://github.com/martianmobile/backtest2live/issues/15) | 0.11 |
| Import an engine's export (Nautilus, LEAN, backtrader, vectorbt, freqtrade, Hummingbot) | `import` — [#7](https://github.com/martianmobile/backtest2live/issues/7) | 0.5 |
| Resting orders vs a queue proxy | `fill-gap` — [#6](https://github.com/martianmobile/backtest2live/issues/6) | 0.2 |
| Taker orders vs the real book, beyond the touch on L2 | `cost-gap` — [#16](https://github.com/martianmobile/backtest2live/issues/16), [#28](https://github.com/martianmobile/backtest2live/issues/28) | 0.3, 0.10 |
| Sweep overfitting: dispersion, IS/OOS stability, plateau, deflated Sharpe, PBO, cardinality inference | `convergence` — [#1](https://github.com/martianmobile/backtest2live/issues/1), [#2](https://github.com/martianmobile/backtest2live/issues/2) | 0.2, 0.9, 0.10 |
| Every check in one report | `preflight` — [#9](https://github.com/martianmobile/backtest2live/issues/9) | 0.8 |
| Performance sheet with a required provenance label | `tearsheet` — [#10](https://github.com/martianmobile/backtest2live/issues/10) | 0.7 |
| The checks as MCP tools | `mcp` — [#8](https://github.com/martianmobile/backtest2live/issues/8) | 0.6 |

Every merge to `main` with a `feat:` or `fix:` title publishes to GitHub Releases and PyPI ([RELEASING.md](RELEASING.md)).

## Next (directional)

- **`run` feeds the checks.** Write the run's orders in the order-log schema, so `bt2live run … --export-orders orders.csv` goes straight into `fill-gap` and `cost-gap`.
- **`run` at both ends of the band.** Fills at the front of the queue and at the `fill-gap` queue proxy, two equity curves on one chart, instead of the optimistic end only.
- **`capacity`** and **`risk`** — the two `preflight` sections that read *not run* today: size before the edge is gone, on public depth; drawdown, exposure and order rate against limits.
- **`robustness`** — outlier-trade drop test, bootstrap CIs on Sharpe, parameter-perturbation sensitivity.
- **`walk-forward`** — multi-fold rolling/anchored stability of a chosen variant.
- **`regime`** — performance by vol/trend regime; flags strategies that only work in one.
- **`parity`** — your own live fills against your backtest of the same orders.
- **Visual report** — parameter-grid heatmap with the plateau and edge highlighted.

---

Contributions welcome. Built by [Martian Mobile](https://martianmobile.com).
