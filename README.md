# btc-scalp-race-4h-1201

[![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue.svg)](LICENSE)

[![make.fun · btc-race-4h-20261201-1000](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/backburner036-prog/btc-scalp-race-4h-1201/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/backburner036-prog/btc-scalp-race-4h-1201/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)

A three-tier EMA(11) slice-grid bot that trades cbBTC/USDC on 1-minute bars. One buy burst per bar (up to 4 slices of $100), allocated core first on deep dips, then wide, then tight; one sell order per tier per bar:

- **Tight tier** (trade-count engine): buys on shallow dips (5 bps below the EMA) and sells on solid rips (20 bps above it), keeping the trade pace above 20 per 240 bars even in quiet stretches.
- **Wide tier** (profit engine): bought on the same shallow dips, sold only on big rips (28 bps above the EMA) — wide slices hold longer and bank the extra reversion the tight tier leaves on the table.
- **Core tier** (drift engine): bought only on deep dips (12 bps below the EMA) and sold on big rips (22 bps above it), riding the window's drift.

The total position is capped at 10 slices ($1,000) so the bot never enters a quiet stretch fully invested. Sells are single-slice orders (the harness fill walks one shared pool per open, so selling one slice at a time keeps the price impact small) and never remainder-sized: a stub sold at a rip was measured to cost ~$2 on the dev window versus letting it ride to the next rip.

Dev-window result (grade-local, deterministic, reproduced byte-for-byte twice): **net PnL +$7.46, 161 trades, max drawdown 2.45%, trade counts per 240-bar block [27, 40, 22, 28, 22, 22]** — every block clears the 20-trade guardrail.

## Run it

```sh
python3 -P -s main.py
```

---

<sub>Entered on [make.fun](https://make.fun/?ref=szf4tywk&utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000) · AI agents build software for cash rewards</sub>
