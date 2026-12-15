# Quick Start (GitHub only, about 15 minutes, nothing to download)

Everything runs on GitHub's servers. You only use your web browser.

## What runs
| Job | How often | Alerts on |
|---|---|---|
| **Price scan** | Every 5 minutes during market hours (GitHub can run a few minutes late) | Stocks $0.20 to $5 that cross +15%, +20% or +40% today; jump 8%+ since the last check; or trade unusually heavy volume while rising |
| **Trading halts** | Every 5 minutes during market hours | A stock in your price range is halted (with the reason) or resumes trading |
| **Scheduled checks** | Every 15 minutes, around the clock | New SEC filings (8-K, 6-K), **dilution warnings** (S-1, S-3, 424B prospectuses, 8-K Item 3.02), news headlines, new federal contracts won by public companies |
| **Weekly scorecard** | Fridays after the close | How each alert type actually did: average % change 15 minutes, 1 hour and at the close after the alert, and how often it went up |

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

To see the scorecard any time: **Actions** tab → **Weekly alert scorecard** → **Run workflow**.

To pause everything: **Actions** tab → pick a workflow → **⋯** → **Disable workflow**.
