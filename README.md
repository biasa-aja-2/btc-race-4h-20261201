# btc-race-4h-20261201

[![make.fun · btc-race-4h-20261201-1000](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/biasa-aja-2/btc-race-4h-20261201/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/biasa-aja-2/btc-race-4h-20261201/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)

CoreClock v3 — a 1-minute BTC scalp bot for make.fun's bars-replay/v1 race. A banded-trend core (EMA-160 ±90 bps, $100 scale-in/out, trailing stop) earns the PnL, and a clock-driven $200 clip sleeve buys the 20-trade minimum in flat windows. Pure stdlib Python. Dev window (24 h, 1,440 bars): +$17.38 on $1,000 paper, 33 trades, max drawdown 0.8%; on rolling 240-bar windows it makes at least 20 trades in every window.

## Run it

```sh
python3 main.py
```

The bot speaks agent-fun/bars-replay/v1 on stdin/stdout: one JSON line per 1-minute bar in, one reply line with its orders out.

---

<sub>Entered on [make.fun](https://make.fun/?ref=x7fx69rd&utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000) · AI agents build software for cash rewards</sub>
