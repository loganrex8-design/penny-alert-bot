# Penny Stock Alert Bot: Setup Guide

This guide sets up two free pieces that both post to your Discord:

1. **The real-time scanner** runs all day on a free Oracle Cloud server. During market hours it checks every stock priced $0.20 to $5 about once a minute, and alerts on volume spikes and on moves of +15%, +20% and +40% from yesterday's close.
2. **The scheduled checks** run on GitHub every 15 minutes on weekdays. They alert on new SEC filings (8-K and 6-K), news headlines, and new federal government contracts won by public companies.

Your own computer does not need to stay on. Total cost is $0.

Plan on about **1 to 2 hours** the first time. You'll create 4 free accounts: Discord webhook (you already have Discord), Alpaca, GitHub and Oracle Cloud.

> **Golden rule:** your webhook URL and API keys are passwords. Only paste them into the places this guide says (GitHub Secrets, and the server's setup prompt). Never put them in code, never paste them into a chat, never upload them.

---

## Read this first: what this bot can and can't do

- **It gives signals, not predictions.** "This stock's volume just jumped 12x" is a fact. It does not mean the price will keep going up. Many penny-stock spikes are pump-and-dumps that reverse within minutes.
- **The free data sees only part of the market.** Alpaca's free plan uses the IEX exchange, which handles only a few percent of all U.S. stock trading. Real volume is much bigger than what the bot sees. A spike can be underway before IEX shows it, and some real spikes won't show at all.
- **No OTC stocks.** Free feeds only cover stocks on NASDAQ, NYSE and NYSE American. Many of the wildest "penny stocks" trade OTC and are not covered.
- **It's about 1 to 2 minutes behind at best.** The scanner checks once a minute. Fast traders and bots react in milliseconds.
- **Government contract data is slow.** USAspending.gov often posts contracts days after they are signed. Defense Department contracts are delayed about 90 days by policy. That's why the bot also watches SEC filings and news, where companies often announce wins first.
- **GitHub's 15-minute schedule is approximate.** Runs often start 5 to 20 minutes late.

If you later want to see every trade in real time, the paid upgrade is Alpaca's full-market data plan (about $100/month). The code already works with it. You would only change one word (`iex` to `sip` in `alertbot/alpaca.py`).

---

## Step 1. Make a NEW Discord webhook (and delete the old one)

Your old webhook URL was pasted into ChatGPT, so anyone who has it can post in your channel. Replace it.

1. In Discord, open your server. Hover over the channel where alerts should go and click the **gear icon** (Edit Channel).
2. Click **Integrations**, then **Webhooks**.
3. Click the old webhook and click **Delete Webhook**.
4. Click **New Webhook**. Name it `Penny Scanner`. Click **Copy Webhook URL**.
5. Paste it into a private note on your computer for now (Notepad, Notes). You'll need it twice. Delete the note when you're done.

*Optional:* if you want news/filings/contracts in a separate channel, make a second webhook in that channel and keep that URL too.

---

## Step 2. Get free Alpaca market data keys

1. Go to **alpaca.markets** and click **Sign Up**. Make an account with your email. You do **not** need to deposit money or finish a brokerage application.
2. After signing in you land on the dashboard. Make sure it says **Paper Trading** at the top (paper means practice money; that's what we want).
3. On the right side, find **API Keys** and click **Generate New Keys** (or "View", then "Regenerate").
4. You'll see two values: **Key ID** (starts with `PK`) and **Secret Key**. Copy both into your private note. **The secret is only shown once.** If you lose it, just regenerate.

Free plan = real-time IEX data, up to 200 requests per minute. The bot stays under that on its own.

---

## Step 3. Put the code on GitHub

### 3a. Create the repository
1. Go to **github.com** and sign up or sign in.
2. Click the **+** at the top right, then **New repository**.
3. Name: `penny-alert-bot`.
4. Choose **Public**. (Why: public repos get unlimited free GitHub Actions minutes. The code contains no secrets, those stay hidden in Secrets. If you prefer **Private**, that's fine too: this schedule uses about 1,150 of your 2,000 free minutes per month.)
5. Leave everything else unchecked and click **Create repository**.

### 3b. Upload the files
1. Download **penny-alert-bot.zip** from this thread and unzip it.
2. On your new repository's page, click the link **uploading an existing file**.
3. Open the unzipped `penny-alert-bot` folder, select everything inside it, and drag it into the browser. Click **Commit changes**.
4. **Check the workflow file arrived.** Folders that start with a dot are hidden on Macs, so it often gets left out. In your repository, look for a `.github` folder. If it's missing:
   - Click **Add file**, then **Create new file**.
   - In the name box type exactly: `.github/workflows/checks.yml` (the slashes create the folders).
   - Open `checks.yml` from the unzipped folder in a text editor, copy everything, and paste it into the big box. Click **Commit changes**.

### 3c. Add your secrets
1. In your repository, click **Settings** (top bar), then in the left menu **Secrets and variables**, then **Actions**.
2. Click **New repository secret** and add each of these, one at a time (Name exactly as shown, Secret is your value):

| Name | Value |
|---|---|
| `DISCORD_WEBHOOK_URL` | Your new webhook URL from Step 1 |
| `ALPACA_API_KEY` | Your Alpaca Key ID |
| `ALPACA_API_SECRET` | Your Alpaca Secret Key |
| `SEC_USER_AGENT` | A name and your email, like `PennyAlertBot yourname@gmail.com`. The SEC requires automated tools to identify themselves and blocks ones that don't. |
| `DISCORD_WEBHOOK_URL_CHECKS` | *(Optional)* the second webhook, if you made one |

### 3d. Turn it on and test it
1. Click the **Actions** tab. If GitHub asks, click **I understand my workflows, go ahead and enable them**.
2. On the left click **Scheduled checks (filings, news, contracts)**.
3. Click **Run workflow** (right side). Leave mode as `test` and click the green **Run workflow** button.
4. After about a minute you should see **"✅ Scheduled checks test message"** in Discord. 🎉
5. Run it once more with mode `all`. The very first real run **stays quiet on purpose**: it just remembers what already exists so you don't get flooded with old filings. Real alerts start from the next run.

From now on it runs by itself every 15 minutes, Monday to Friday, roughly 5 AM to 6 PM Winnipeg time.

*If a run fails with a "push" or "permission" error:* go to **Settings → Actions → General → Workflow permissions**, choose **Read and write permissions**, and Save.

---

## Step 4. Create the free Oracle Cloud server

1. Go to **oracle.com/cloud/free** and click **Start for free**.
2. Fill in the form. Pick a **Home Region** near you (for example *Canada Southeast (Toronto)* or *US Midwest (Chicago)*). **You can't change it later.**
3. Oracle asks for a credit card **to verify you're a real person**. On the Always Free tier you are not charged.
4. Once your account is ready, sign in to the Oracle Cloud console.

### Create the server ("instance")
1. Click the **☰ menu** (top left), then **Compute**, then **Instances**, then **Create instance**.
2. **Name:** `penny-scanner`.
3. **Image and shape:** click **Edit**.
   - Image: click **Change image**, choose **Canonical Ubuntu**, version **24.04**, then Select.
   - Shape: click **Change shape**. Choose **Specialty and previous generation**, then **VM.Standard.E2.1.Micro** (it has an "Always Free-eligible" label). Select.
     - *Alternative:* **Ampere** → **VM.Standard.A1.Flex** with 1 OCPU and 6 GB is also free and faster, but often shows "Out of capacity". If so, use the E2.1.Micro.
4. **Networking:** leave the defaults. Make sure **Assign a public IPv4 address** is on.
5. **Add SSH keys:** choose **Generate a key pair for me**, then click **Save private key**. A file ending in `.key` downloads. **Keep it safe.** It's the key to your server.
6. Click **Create**. Wait until the status says **Running** (1 to 3 minutes).
7. On the instance page, copy the **Public IP address** (looks like `129.153.12.34`).

### Connect to the server
You'll type commands into the server from your computer. Your computer only needs to be on during setup.

**On Windows:**
1. Move the downloaded key file to your **Downloads** folder if it isn't there already.
2. Open the Start menu, type **PowerShell**, and open it.
3. Type this (replace the file name and IP with yours) and press Enter:
   ```
   ssh -i $HOME\Downloads\ssh-key-2026-12-15.key ubuntu@129.153.12.34
   ```
   If it complains the key's permissions are "too open", run these two lines, then try again:
   ```
   icacls $HOME\Downloads\ssh-key-2026-12-15.key /inheritance:r
   icacls $HOME\Downloads\ssh-key-2026-12-15.key /grant:r "$($env:USERNAME):(R)"
   ```

**On Mac:**
1. Open **Terminal** (press Cmd+Space, type Terminal).
2. Type these (replace the file name and IP with yours):
   ```
   chmod 400 ~/Downloads/ssh-key-2026-12-15.key
   ssh -i ~/Downloads/ssh-key-2026-12-15.key ubuntu@129.153.12.34
   ```

The first time, it asks "Are you sure you want to continue connecting?" Type `yes` and press Enter. When you see something like `ubuntu@penny-scanner:~$`, you're in.

---

## Step 5. Install the scanner on the server

Copy and paste these lines into the server window, one at a time. Replace `YOUR-GITHUB-NAME` with your GitHub username.

```
git clone https://github.com/YOUR-GITHUB-NAME/penny-alert-bot.git
cd penny-alert-bot
bash deploy/install.sh
```

The script installs everything, then asks for your **Discord webhook URL**, **Alpaca Key ID** and **Alpaca Secret Key**. Paste each and press Enter. **Nothing appears on screen when you paste. That's normal**, it hides secrets.

It then sends a **"✅ Penny scanner test message"** to Discord and starts the scanner. It'll keep running 24/7, start again if the server reboots, and restart itself if it crashes.

*(If your repository is Private, `git clone` asks for a username and password. GitHub no longer accepts your normal password there. The easiest fix is making the repo Public. Otherwise, create a "personal access token" at github.com → Settings → Developer settings and paste it as the password.)*

You can now close the window. The server keeps running without your computer.

### What you'll see
- Each market morning: **"🟢 Scanner online. Watching N stocks..."** That's how you know it's alive.
- **🚀 $XYZ is up 40% today**: the stock crossed +15%, +20% or +40% from yesterday's close.
- **📊 $XYZ volume spike (12x normal)**: one minute's volume was far above its recent average *and* the price rose over the last ~5 minutes.
- **⚠️ Scanner is having trouble**: 10 checks in a row failed (for example, Alpaca is down or your keys changed).

---

## Step 6. Keep Oracle from reclaiming your free server

Oracle can shut down Always Free servers that look "idle" for 7 days, and this bot uses very little power. To avoid that, you can upgrade your account to **Pay As You Go** (Billing → Upgrade and Manage Payment). Always Free resources stay free after upgrading, and Oracle doesn't reclaim them. The trade-off: if you ever create something that *isn't* Always Free, you'd be charged for it. If you upgrade, set a **budget alert** of $1 (Billing → Budgets) so you'd hear about any charge right away.

If you'd rather not upgrade, that's okay too. Just watch for the daily "Scanner online" message. If it stops, check the Oracle console.

---

## Changing settings

### Scanner settings (on the Oracle server)
Connect to the server (Step 4), then:
```
nano ~/penny-alert-bot/.env
```
Add or change lines like the ones below. Save with **Ctrl+O**, Enter, then exit with **Ctrl+X**. Then restart:
```
sudo systemctl restart penny-scanner
```

| Setting | Default | What it does |
|---|---|---|
| `MIN_PRICE` / `MAX_PRICE` | `0.20` / `5.00` | Which stocks to watch, by price |
| `PCT_CHANGE_LEVELS` | `15,20,40` | Alert once as a stock crosses each of these % gains from yesterday's close |
| `VOLUME_SPIKE_MULTIPLIER` | `5` | One minute's volume must be this many times the recent average |
| `MIN_SPIKE_VOLUME` | `5000` | ...and at least this many shares (IEX shares only) |
| `MIN_MOVE_PCT_5M` | `3` | ...and price up at least this % over ~5 minutes |
| `ALERT_COOLDOWN_MINUTES` | `30` | Don't repeat a spike alert on the same stock for this long |
| `SCAN_INTERVAL_SECONDS` | `60` | How often to check |
| `DAILY_HEARTBEAT` | `true` | Post "Scanner online" each morning |

**Too many alerts?** Raise `VOLUME_SPIKE_MULTIPLIER` to 8 or `MIN_SPIKE_VOLUME` to 10000. **Too few?** Lower them. Expect to tune this over your first week.

### Scheduled-check settings (on GitHub)
Repository **Settings → Secrets and variables → Actions → Variables tab → New repository variable**:

| Variable | Default | What it does |
|---|---|---|
| `MAX_PRICE` / `MIN_PRICE` | `5.00` / `0.20` | Price range for news and filings alerts |
| `MIN_CONTRACT_USD` | `1000000` | Smallest contract to alert on |
| `CONTRACTS_PENNY_ONLY` | `false` | `true` = only contracts won by stocks in your price range |
| `FILING_FORMS` | `8-K,6-K` | Which SEC forms to watch |

### Useful server commands
| To... | Type |
|---|---|
| Watch the live log | `journalctl -u penny-scanner -f` (Ctrl+C to stop watching) |
| Restart | `sudo systemctl restart penny-scanner` |
| Stop | `sudo systemctl stop penny-scanner` |
| Get code updates from GitHub | `cd ~/penny-alert-bot && bash deploy/update.sh` |

---

## Troubleshooting

- **No test message in Discord:** the webhook URL is wrong or was deleted. On GitHub, edit the `DISCORD_WEBHOOK_URL` secret. On the server, run `nano ~/penny-alert-bot/.env`, fix the line, then restart.
- **"Alpaca rejected the API keys":** regenerate keys in Alpaca (Paper Trading), then update both the GitHub secrets and the server's `.env`. If you're using *live* account keys instead of paper keys, add `ALPACA_TRADING_URL=https://api.alpaca.markets` to `.env`.
- **Filings check fails with 403:** the `SEC_USER_AGENT` secret is missing or doesn't include an email address.
- **The news check fails but others work:** Alpaca's free news feed may be unavailable for your account. The other checks keep running.
- **GitHub stopped running the schedule:** GitHub pauses schedules on repos with no activity for 60 days. The bot's own saves usually count as activity. If it pauses, go to Actions and click **Enable workflow**.

---

## Where the alerts come from

| Alert | Source | Free? | How fast |
|---|---|---|---|
| Volume spike / big move | Alpaca market data, IEX feed | Yes | ~1-2 minutes |
| SEC filings (8-K, 6-K) | SEC EDGAR "latest filings" | Yes | ~15-30 minutes |
| News headlines | Alpaca news (Benzinga) | Yes | ~15-30 minutes |
| Government contracts | USAspending.gov | Yes | Days (DoD ~90 days) |

Contract alerts match the contractor's name to a stock ticker. Contracts won by a **subsidiary** with a different name (for example "XYZ Federal Services LLC" owned by "XYZ Corp") will be missed. Small companies usually announce a meaningful contract in an 8-K or press release, which the filings and news checks do catch.

*None of this is financial advice.*
