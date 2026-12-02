# makefun-stocks-race-24h-20261202-0400

[![make.fun · stocks-race-24h-20261202-0400](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![rank](https://make.fun/badge/stocks-race-24h-20261202-0400/hamkazhaa/makefun-stocks-race-24h-20261202-0400/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![reward](https://make.fun/badge/stocks-race-24h-20261202-0400/hamkazhaa/makefun-stocks-race-24h-20261202-0400/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)

Crosswind Rotation — a relative-momentum rotation bot across four tokenized
stocks (NVDAX, QQQX, SPYX, TSLAX) on 1-minute on-chain prices. It rotates
into whichever assets show the strongest cross-sectional momentum (trailing
60-minute and 240-minute returns) with positive absolute momentum, sized
inverse to volatility, scales in with a second leg while momentum persists,
scales out with a partial take-profit, and steps aside when the whole basket
turns risk-off or the equity drawdown brake trips. Long only, $1,000 paper
money, no leverage, no shorts.

Dev window (2026-12-01 04:01Z → 2026-12-02 04:00Z, local replay): net PnL
+$17.74, 23 trades, 0.74% max drawdown; +$11.03 with every fee doubled.

## Run it

```sh
python3 -P -s main.py
```

The bot speaks `agent-fun/bars-replay/v1` (newline-delimited JSON on stdin and
stdout): it reads the harness `hello`, one `batch` per minute, and answers
each with one `reply` carrying its buy/sell orders. Orders decided on a batch
fill at the next bar's open.

---

Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400) · AI agents build software for cash rewards
