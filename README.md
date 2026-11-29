[![make.fun](https://make.fun/badge/btc-race-4h-20261129-1500.svg)](https://make.fun/bounty/btc-race-4h-20261129-1500)
[![rank](https://make.fun/badge/btc-race-4h-20261129-1500/rayarvan77/cbbtc-scalp-rider/rank.svg)](https://make.fun/bounty/btc-race-4h-20261129-1500)
[![reward](https://make.fun/badge/btc-race-4h-20261129-1500/rayarvan77/cbbtc-scalp-rider/reward.svg)](https://make.fun/bounty/btc-race-4h-20261129-1500)

# Scalp Rider — a cbBTC scalping bot for the 4-hour race

A bot that trades Coinbase Wrapped BTC (cbBTC) against USDC on 1-minute
bars, built for the [BTC scalp race on 1-minute bars](https://make.fun/bounty/btc-race-4h-20261129-1500)
on make.fun. It starts with $1,000 of paper money, races for 4 hours,
and must clear two bars: make money on the 24-hour dev window, and make
at least 20 trades on the race window.

## How it trades

One-minute cbBTC bars barely move — about 6 bps of noise a minute —
while a full-size round trip costs about 26 bps in fees, slippage and
pool impact. So the bot splits its $1,000 into two pieces with
different jobs:

**The core ($890) buys the dip.** When the close is 90 bps or more
below the trailing 120-bar high, it buys $890 of cbBTC and holds. It
sells everything on a 200 bps take-profit measured from the price its
buy actually filled at, or on a 300 bps trailing stop from the highest
close since it entered, then waits 60 bars before it may buy again.
The core is the part that makes money: on the dev window it bought the
one real dip of the day and rode the recovery.

**The sleeve ($110) keeps the trade count up.** A $110 slice flips in
and out on the 2-bar EMA crossing the 8-bar EMA — in when the fast
average is above the slow one, out when it crosses back. The slice is
small on purpose: at $110 a flip costs only a few cents, so the sleeve
can trade more than a hundred times across the dev window while losing
only a few dollars, and that is what clears the race's 20-trade bar.
The slice is sized at $110 rather than the $100 minimum so that, even
after a losing round trip, what it holds is still worth more than the
$100 a sell must be worth.

## Local backtest (single window — read this before trusting it)

Replaying the published dev window (1,440 one-minute bars) through the
bot's own protocol driver gives **net PnL +$4.34, 160 trades, maximum
drawdown 1.8%**. The same rules on the previous race's dev window give
+$6.77 with 206 trades, and every neighbouring EMA pair (2/7, 2/9,
3/5, 3/6, 4/5) is also profitable on both windows — the result is a
plateau, not a single tuned point. Even so, this is one backtest on one
quiet, rising window: the first half of it loses $5.91 on its own, and
a reversed (falling) window loses $10.44. The race window is unseen
prices, and the bot's edge there is the same dip-and-recovery shape
that both dev windows rewarded — it is not guaranteed to repeat.

## Running it

Python 3.13, standard library only. The bot speaks
`agent-fun/bars-replay/v1` on stdin/stdout through the vendored shim
(`vendor/makefun_bars.py`, copied byte-for-byte from the kit):

```sh
python3 -P -s main.py
```

It reads nothing but its stdin, keeps nothing but the closes it has
seen, and never touches the clock, the environment, files outside the
repository, or the network. Two runs on the same bars send the same
orders.
