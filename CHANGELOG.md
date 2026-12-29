# [0.17.0](https://github.com/martianmobile/backtest2live/compare/v0.16.0...v0.17.0) (2026-12-29)


### Features

* worker extra, the hosted worker's libraries at its versions ([#58](https://github.com/martianmobile/backtest2live/issues/58)) ([0f515d0](https://github.com/martianmobile/backtest2live/commit/0f515d0f6015651e7caf600355e886657f882a27))

# [0.16.0](https://github.com/martianmobile/backtest2live/compare/v0.15.0...v0.16.0) (2026-12-28)


### Features

* bt2live register, send a strategy package to the hosted paper worker ([#57](https://github.com/martianmobile/backtest2live/issues/57)) ([db491ca](https://github.com/martianmobile/backtest2live/commit/db491ca30ff001860d919c44e0cc420a2c4dc79b))

# [0.15.0](https://github.com/martianmobile/backtest2live/compare/v0.14.1...v0.15.0) (2026-12-22)


### Features

* **targets:** a revision trades only the symbols whose target changed ([#56](https://github.com/martianmobile/backtest2live/issues/56)) ([f2a728c](https://github.com/martianmobile/backtest2live/commit/f2a728c4bf05b1a78fcb009863af1d4606773b17)), closes [#55](https://github.com/martianmobile/backtest2live/issues/55)

## [0.14.1](https://github.com/martianmobile/backtest2live/compare/v0.14.0...v0.14.1) (2026-12-10)


### Bug Fixes

* **targets:** require trading-engine-interface>=0.57.1 ([#51](https://github.com/martianmobile/backtest2live/issues/51)) ([d685e16](https://github.com/martianmobile/backtest2live/commit/d685e16a4be7458967f003d558f7c64bd090f0bd)), closes [#47](https://github.com/martianmobile/backtest2live/issues/47)

# [0.14.0](https://github.com/martianmobile/backtest2live/compare/v0.13.0...v0.14.0) (2026-12-10)


### Features

* targets replay venue rules (step, min notional), non-ASCII contracts and archive fixes ([#50](https://github.com/martianmobile/backtest2live/issues/50)) ([b543487](https://github.com/martianmobile/backtest2live/commit/b54348702bab3d6e94604d23c8f31cb1ee7d3bbc)), closes [#47](https://github.com/martianmobile/backtest2live/issues/47)

# [0.13.0](https://github.com/martianmobile/backtest2live/compare/v0.12.0...v0.13.0) (2026-12-09)


### Features

* bt2live targets replay and the paper ledger, plus a targets API client ([#49](https://github.com/martianmobile/backtest2live/issues/49)) ([25d8ccb](https://github.com/martianmobile/backtest2live/commit/25d8ccb0e3fe025ed74b32644407a85b3a25f7ca))

# [0.12.0](https://github.com/martianmobile/backtest2live/compare/v0.11.1...v0.12.0) (2026-12-09)


### Features

* bt2live targets validate, offline checks for target-position messages ([#48](https://github.com/martianmobile/backtest2live/issues/48)) ([5570d2a](https://github.com/martianmobile/backtest2live/commit/5570d2a27a956e7484d4b61af957b7b601e4ef09)), closes [#47](https://github.com/martianmobile/backtest2live/issues/47)

## [0.11.1](https://github.com/martianmobile/backtest2live/compare/v0.11.0...v0.11.1) (2026-12-08)


### Bug Fixes

* bt2live run's orders feed fill-gap: CSV order-log export and a book on the venue's tick ([#46](https://github.com/martianmobile/backtest2live/issues/46)) ([e78f30c](https://github.com/martianmobile/backtest2live/commit/e78f30c4ec1fa9d24351124038756075e41f23fa)), closes [#45](https://github.com/martianmobile/backtest2live/issues/45) [#15](https://github.com/martianmobile/backtest2live/issues/15)

# [0.11.0](https://github.com/martianmobile/backtest2live/compare/v0.10.0...v0.11.0) (2026-11-28)


### Features

* bt2live run, a local candle-replay backtest for a strategy written against trading-engine-interface ([#43](https://github.com/martianmobile/backtest2live/issues/43)) ([ea96c16](https://github.com/martianmobile/backtest2live/commit/ea96c166ed0891b4cf03f295ecd17edc889e53e4)), closes [#15](https://github.com/martianmobile/backtest2live/issues/15) [#15](https://github.com/martianmobile/backtest2live/issues/15) [#15](https://github.com/martianmobile/backtest2live/issues/15) [martianmobile/inf-trading-engine#981](https://github.com/martianmobile/inf-trading-engine/issues/981)

# [0.10.0](https://github.com/martianmobile/backtest2live/compare/v0.9.0...v0.10.0) (2026-10-25)


### Features

* **convergence:** cardinality-first column inference and --describe ([#41](https://github.com/martianmobile/backtest2live/issues/41)) ([1577c21](https://github.com/martianmobile/backtest2live/commit/1577c211c04d2d2aaae952f2f234af09697bd058)), closes [#1](https://github.com/martianmobile/backtest2live/issues/1) [#40](https://github.com/martianmobile/backtest2live/issues/40) [#1](https://github.com/martianmobile/backtest2live/issues/1)
* **cost-gap:** price beyond the touch from real L2 depth when the source is L2 ([#35](https://github.com/martianmobile/backtest2live/issues/35)) ([6934205](https://github.com/martianmobile/backtest2live/commit/6934205fb01d2bfde25fcca0cccfe56be632d1f2)), closes [#28](https://github.com/martianmobile/backtest2live/issues/28) [#28](https://github.com/martianmobile/backtest2live/issues/28)

# [0.9.0](https://github.com/martianmobile/backtest2live/compare/v0.8.0...v0.9.0) (2026-10-25)


### Features

* **convergence:** deflated Sharpe and PBO guard against sweep overfitting ([#40](https://github.com/martianmobile/backtest2live/issues/40)) ([dd41a70](https://github.com/martianmobile/backtest2live/commit/dd41a706fbe5a1e403de5c4e32e7d77d217d0296)), closes [#2](https://github.com/martianmobile/backtest2live/issues/2) [#2](https://github.com/martianmobile/backtest2live/issues/2) [#2](https://github.com/martianmobile/backtest2live/issues/2)

# [0.8.0](https://github.com/martianmobile/backtest2live/compare/v0.7.0...v0.8.0) (2026-10-25)


### Features

* bt2live preflight — every check in one report, pass / warn / fail / not run ([#38](https://github.com/martianmobile/backtest2live/issues/38)) ([ea71e8e](https://github.com/martianmobile/backtest2live/commit/ea71e8e2bcbd41cabe4e0c403bc7eb032cf2a2a7)), closes [#9](https://github.com/martianmobile/backtest2live/issues/9) [#34](https://github.com/martianmobile/backtest2live/issues/34) [#34](https://github.com/martianmobile/backtest2live/issues/34)

# [0.7.0](https://github.com/martianmobile/backtest2live/compare/v0.6.0...v0.7.0) (2026-10-25)


### Features

* bt2live tearsheet — performance sheet with a required provenance label ([#36](https://github.com/martianmobile/backtest2live/issues/36)) ([dc9ae2d](https://github.com/martianmobile/backtest2live/commit/dc9ae2d8b7338c7c4e26579bbe0019ae6a24dc01)), closes [#10](https://github.com/martianmobile/backtest2live/issues/10) [#7](https://github.com/martianmobile/backtest2live/issues/7)

# [0.6.0](https://github.com/martianmobile/backtest2live/compare/v0.5.0...v0.6.0) (2026-10-25)


### Features

* bt2live mcp — the checks as MCP tools for any AI assistant (stdio) ([#39](https://github.com/martianmobile/backtest2live/issues/39)) ([9130051](https://github.com/martianmobile/backtest2live/commit/913005185eb7dfb4a6b96cefcab22c4bdd11a255)), closes [#8](https://github.com/martianmobile/backtest2live/issues/8)

# [0.5.0](https://github.com/martianmobile/backtest2live/compare/v0.4.1...v0.5.0) (2026-10-25)


### Features

* bt2live import — one order-log schema and importers for six engines ([#34](https://github.com/martianmobile/backtest2live/issues/34)) ([7a333fd](https://github.com/martianmobile/backtest2live/commit/7a333fdd6eb381b4ab8a40cf0671378922f8cee9)), closes [#7](https://github.com/martianmobile/backtest2live/issues/7) [#7](https://github.com/martianmobile/backtest2live/issues/7) [#37](https://github.com/martianmobile/backtest2live/issues/37)

## [0.4.1](https://github.com/martianmobile/backtest2live/compare/v0.4.0...v0.4.1) (2026-10-18)


### Bug Fixes

* tick inference follows a venue tick change inside the window ([#30](https://github.com/martianmobile/backtest2live/issues/30)) ([39f1df3](https://github.com/martianmobile/backtest2live/commit/39f1df31e5443921935fd36d14d74054959590e5))

# [0.4.0](https://github.com/martianmobile/backtest2live/compare/v0.3.0...v0.4.0) (2026-10-15)


### Features

* Bybit public L2 archive as a venue; OKX and Bybit L2 day files via --l2 ([#27](https://github.com/martianmobile/backtest2live/issues/27)) ([7fe3b8d](https://github.com/martianmobile/backtest2live/commit/7fe3b8dfe7fb0d9835d15b9d18584746bb807164)), closes [#26](https://github.com/martianmobile/backtest2live/issues/26) [#28](https://github.com/martianmobile/backtest2live/issues/28) [#24](https://github.com/martianmobile/backtest2live/issues/24)

# [0.3.0](https://github.com/martianmobile/backtest2live/compare/v0.2.0...v0.3.0) (2026-10-15)


### Bug Fixes

* **fill-gap:** off-grid price guard trips on the share, not a single row ([#22](https://github.com/martianmobile/backtest2live/issues/22)) ([3de66dc](https://github.com/martianmobile/backtest2live/commit/3de66dc3466f813c9055b82421bde05f6e255da5)), closes [#21](https://github.com/martianmobile/backtest2live/issues/21)


### Features

* cost-gap evaluator — backtest taker orders re-priced on the real book ([#23](https://github.com/martianmobile/backtest2live/issues/23)) ([e5f9fb0](https://github.com/martianmobile/backtest2live/commit/e5f9fb05771ad35a9fe39ab7b5eea71906c191fb))

# [0.2.0](https://github.com/martianmobile/backtest2live/compare/v0.1.0...v0.2.0) (2026-10-02)


### Features

* backtest2live package + bt2live CLI, tests and CI ([#12](https://github.com/martianmobile/backtest2live/issues/12)) ([f6b970b](https://github.com/martianmobile/backtest2live/commit/f6b970b44d5d711f2f7bf9197abab5776a4611aa)), closes [#11](https://github.com/martianmobile/backtest2live/issues/11)
* fill-gap evaluator — backtest fills vs a queue proxy ([#13](https://github.com/martianmobile/backtest2live/issues/13)) ([a3663c4](https://github.com/martianmobile/backtest2live/commit/a3663c4ba42f7979bf534d9fddd8f31a92e2a5f0)), closes [throu#prints](https://github.com/throu/issues/prints) [throu#fills](https://github.com/throu/issues/fills)
