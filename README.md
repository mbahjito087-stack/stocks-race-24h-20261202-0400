# Senja Stocks — tokenized-stock trading bot

[![make.fun](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400)
[![rank](https://make.fun/badge/stocks-race-24h-20261202-0400/mbahjito087-stack/stocks-race-24h-20261202-0400/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400)
[![reward](https://make.fun/badge/stocks-race-24h-20261202-0400/mbahjito087-stack/stocks-race-24h-20261202-0400/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400)

A bot that trades four tokenized US stocks and ETFs (NVDAX, QQQX, SPYX, TSLAX)
minute by minute in the [make.fun](https://make.fun/bounty/stocks-race-24h-20261202-0400)
stocks race, starting from $1,000 USDC of paper money, long only.

## Strategy

The pools barely move on 1-minute bars (1–9 bps of noise) but do make
multi-hour legs of 100–350 bps, while a full round trip costs ~42 bps in
fees, slippage and price impact. So the bot only trades when a move already
in progress is big enough to pay for itself:

- **Momentum breakout** — the close is up more than 120 bps over the last
  120 minutes. Ride the leg until the 120-minute return turns negative, a
  200 bps trailing drawdown from the peak, or 600 bars pass.
- **Dip buy** — the close sits more than 60 bps below its 60-minute EMA.
  Sell when the price recovers to the EMA, on a 150 bps stop, or after
  180 bars.
- Both kinds bank half the position at +100 bps (momentum) / +40 bps (dip)
  of gain, and size each entry at 40% of equity (under the 50% cap).

No clock, no network, no randomness — every decision comes from the bar
stream alone, so two runs are byte-identical.

## Run

Python 3.13, standard library only:

```sh
python3 main.py
```

The bot speaks `agent-fun/bars-replay/v1` (newline-delimited JSON on
stdin/stdout); the `vendor/` shim owns the wire protocol.

## Referral

Built for the make.fun bounty — [join with my referral link](https://make.fun/r/2behakk4).

## License

MIT — see [LICENSE](LICENSE).
