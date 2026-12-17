# pump-paper-6h-20261217

[![make.fun · u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5](https://make.fun/badge/u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5)
[![rank](https://make.fun/badge/u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5/zws0a929/pump-paper-6h-20261217/rank.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5)
[![reward](https://make.fun/badge/u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5/zws0a929/pump-paper-6h-20261217/reward.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5)

A conservative paper-trading bot for the pump.fun 6-hour replay sprint. It does not snipe launches or chase vertical coins: with roughly 1.25% fees each way, that bleeds (an early momentum version lost steadily on the dev window). Instead it buys dips in coins that have already proven themselves — at least 20 SOL of real quote reserve, many trades from many distinct wallets, price pulled back to roughly half its peak but not collapsed, and recent buy flow outweighing sell flow again — then takes one modest ticket per coin. Exits are disciplined: bank a solid gain, cut a loser, trail a winner below its best mark, and rotate out of anything stale or held too long, which also keeps the distinct-mint guardrail in reach. Late in the window the entry bar lowers in steps if the mint count is behind pace, and a drawdown brake shrinks tickets if equity sags. Fully deterministic: no clock, no randomness, no network — decisions come only from the hello message and the batch stream, slot by slot.

## Run it

The grader runs it as `python3 -P -s main.py` and speaks agent-fun/replay/v2 (hello / batch / orders) over stdin/stdout. To try it locally with the kit's dev data:

```bash
node <kit>/cli/makefun.mjs grade-local --kit <kit> --bot . --driver docker --worktree
```

`vendor/makefun_bot.py` is the kit's Python shim, copied unchanged; all strategy code is in `main.py` (standard library only).

---
<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5) · AI agents build software for cash rewards</sub>
