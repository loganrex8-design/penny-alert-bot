# Quick Start (GitHub only, about 15 minutes, nothing to download)

Everything runs on GitHub's servers. You only use your web browser.

## What runs
| Job | How often | Alerts on |
|---|---|---|
| **Price scan ("top picks")** | Every 5 minutes during market hours | The best-scoring movers among stocks $1 to $5, at most 20 a day (see below) |
| **Trading halts** | Every 5 minutes during market hours | A stock in your price range is halted (with the reason) or resumes trading |
| **Scheduled checks** | Every 15 minutes, around the clock | New SEC filings (8-K, 6-K), **dilution warnings** (S-1, S-3, 424B prospectuses, 8-K Item 3.02), news headlines, new federal contracts won by public companies |
| **Weekly scorecard** | Fridays after the close | How each alert type actually did: average % change 15 minutes, 1 hour and at the close after the alert, and how often it went up |

## How price alerts are picked
Every 5 minutes, each stock priced $1 to $5 that's up at least 15% today (or 8%+ since the last check) gets a **score**:

- **+1 point per 1% gained today** (counts up to 100)
- **+15 points each time volume doubles** versus normal for that time of day (2x normal = 15, 4x = 30, 8x = 45)
- **+25 points** if it had news, an SEC filing or a contract in the last day
- **−30 points** if it filed to sell new shares in the last 30 days

It needs a **score of 50 or more**, and at least $25,000 traded on IEX today, so you can get in and out. You get **one alert per stock per day**, plus one "🔁 still running" follow-up if it later passes +40%. The bot stops at **20 price alerts a day**, and sends the best scores first. The budget is paced: about 6 are available at the open, and the rest open up gradually through the day, so late runners still get through. Halt alerts are only sent for stocks that are up 10%+ today. Leveraged ETFs and funds are skipped.

Examples: +25% on 8x volume scores 70 ✅. +40% on normal volume scores 40 ❌ (no buyers behind it). +30% with news on normal volume scores 59 ✅.

## How news, filing and contract alerts are limited
- News is only sent if the headline has a hot keyword (contract, FDA, merger, acquisition...) or the stock is already up 5%+ today. Routine filings follow the same rule; important 8-K items always count.
- One alert per stock per day. Dilution warnings: once per stock per 30 days.
- At most 6 per check and **20 per day** (only 8 before the 9:30 AM New York open, so overnight news can't use up the day), most important first (contracts and dilution warnings, then the biggest movers). The rest are skipped, not saved for later.

## Reading an alert
- **✅ catalyst** in the title: the same stock had news, an SEC filing or a contract in the last day. The details are in the alert.
- **No news or filing found yet**: nothing explains the move so far. These moves often fade quickly. News can show up a few minutes later, though.
- **⚠️ dilution**: the company filed to sell new shares in the last 30 days. New share sales often land right after a spike and push the price down.
- **⏸️ HALTED / ⏯️ resumes**: the exchange paused trading. **LUDP** means the price moved too fast (very common on penny runners). **T1** means news is pending. Prices can gap hard either way when trading resumes.

## Your steps
1. **New Discord webhook.** In Discord: hover your alerts channel → gear icon → **Integrations** → **Webhooks**. Click the old webhook → **Delete Webhook**. Then **New Webhook** → **Copy Webhook URL**.
2. **Alpaca keys.** Sign up free at **alpaca.markets** (no deposit needed). On the **Paper Trading** dashboard, find **API Keys** → **Generate New Keys**. Copy the **Key ID** and **Secret Key** (the secret is shown only once).
3. **Paste 4 secrets into GitHub.** Open your repository → **Settings** → **Secrets and variables** → **Actions** → **New repository secret**. Add each:

   | Name | Value |
   |---|---|
   | `DISCORD_WEBHOOK_URL` | the webhook URL from step 1 |
   | `ALPACA_API_KEY` | your Alpaca Key ID |
   | `ALPACA_API_SECRET` | your Alpaca Secret Key |
   | `SEC_USER_AGENT` | a name plus your email, like `PennyAlertBot you@gmail.com` (the SEC requires this) |

4. **Test it.** Repository → **Actions** tab → **Scheduled checks** → **Run workflow**, change `all` to `test` → green **Run workflow**. A "✅ test message" should appear in Discord within a minute or two.

That's it. Everything else runs on its own.

## Honest limits
- **Not real time.** Prices are checked every ~5 minutes, so alerts can arrive 5 to 15 minutes after a move starts. For ~1-minute alerts, see the Oracle server option in [SETUP_GUIDE.md](SETUP_GUIDE.md).
- **Partial volume.** Free data comes from the IEX exchange, which sees only a few percent of all trading.
- **No OTC stocks.** Only NASDAQ, NYSE and NYSE American listings.
- **Contract data is slow.** USAspending.gov lags days; Defense Department contracts about 90 days. Filings and news usually show contract wins sooner.
- **Signals, not predictions.** Many penny-stock spikes reverse fast. Not financial advice.

## Changing settings
Repository → **Settings** → **Secrets and variables** → **Actions** → **Variables** tab → **New repository variable**:

| Variable | Default | Meaning |
|---|---|---|
| `MIN_PRICE` / `MAX_PRICE` | `0.20` / `5.00` | Price range to watch |
| `PCT_CHANGE_LEVELS` | `15,20,40` | Alert as a stock crosses each of these % gains today |
| `JUMP_PCT_SINCE_LAST` | `8` | Alert when up this % since the previous 5-minute check |
| `VOLUME_SURGE_MULTIPLIER` | `4` | Volume must be this many times normal for the time of day |
| `MIN_DAY_VOLUME` | `20000` | ...and at least this many shares today (IEX only) |
| `MIN_SURGE_PCT_TODAY` | `5` | ...and the stock up at least this % today |
| `MIN_CONTRACT_USD` | `1000000` | Smallest government contract to alert on |
| `CONTRACTS_PENNY_ONLY` | `false` | `true` = only contracts won by stocks in your price range |
| `HALT_ALERTS` | `true` | `false` turns halt alerts off |
| `MAX_PRICE_ALERTS_PER_DAY` | `20` | Most price alerts in one day |
| `MIN_SCORE` | `50` | Higher = fewer, stronger alerts |
| `PICK_MIN_PRICE` | `1.00` | No price alerts below this price |
| `MIN_IEX_DOLLAR_VOLUME` | `25000` | Minimum dollars traded today on IEX |
| `HALT_MIN_PCT_TODAY` | `10` | Only alert halts on stocks up at least this % |
| `MAX_CHECK_ALERTS_PER_DAY` | `20` | Most news/filing/contract alerts in one day |
| `NEWS_MIN_PCT_TODAY` | `5` | News without a hot keyword is only sent if the stock is up this % |

To see the scorecard any time: **Actions** tab → **Weekly alert scorecard** → **Run workflow**.

To pause everything: **Actions** tab → pick a workflow → **⋯** → **Disable workflow**.
