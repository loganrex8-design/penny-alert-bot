# Oracle Server Setup (browser only, about 30-45 minutes)

This moves the price scanner onto a free Oracle Cloud server, where it checks every stock priced $0.20 to $5 **every minute**, all day, with halt alerts, catalyst/dilution tags and the weekly scorecard. Everything happens in your web browser. You don't download anything.

The news, SEC filing and contract checks keep running on GitHub as they do now.

> **Tip for pasting:** in the Oracle "Cloud Shell" window, paste with **Ctrl+Shift+V** (Windows) or **Cmd+V** (Mac), or right-click → Paste.

---

## 1. Create your free Oracle account (10-15 min)
1. Go to **[oracle.com/cloud/free](https://www.oracle.com/cloud/free/)** and click **Start for free**.
2. Fill in the form. For **Home Region**, pick one near you, like **Canada Southeast (Toronto)** or **US Midwest (Chicago)**. You can't change it later.
3. Oracle asks for a credit card **to verify you're a real person**. Always Free resources aren't charged.
4. Wait for the "account ready" email (usually a few minutes), then sign in.

## 2. Make a key in Cloud Shell (2 min)
1. In the Oracle console, click the **Developer tools** icon at the top right (it looks like `>_` or a code bracket), then **Cloud Shell**. A black terminal opens at the bottom of the page. Give it a minute to start.
2. Paste this line and press **Enter**:
   ```
   [ -f ~/.ssh/id_ed25519 ] || ssh-keygen -t ed25519 -N "" -f ~/.ssh/id_ed25519 -q; cat ~/.ssh/id_ed25519.pub
   ```
3. It prints one long line starting with `ssh-ed25519`. **Select and copy that whole line.** It's a "public key", which is safe to share. (Its private half stays inside Cloud Shell.)

## 3. Create the free server (5 min)
1. Click the **☰ menu** (top left) → **Compute** → **Instances** → **Create instance**.
2. **Name:** `penny-scanner`.
3. **Image:** click **Change image** → **Ubuntu** → **Canonical Ubuntu 24.04** → **Select**.
4. **Shape:** click **Change shape** → **Specialty and previous generation** → **VM.Standard.E2.1.Micro** (it shows an *Always Free-eligible* label) → **Select**.
5. **Networking:** leave as is. Make sure **Assign a public IPv4 address** is on.
6. **Add SSH keys:** choose **Paste public keys** and paste the `ssh-ed25519 ...` line from step 2.
7. Click **Create**. Wait until it says **Running** (1-3 min), then copy the **Public IP address** (like `129.153.12.34`).

## 4. Install the scanner (5-10 min)
1. Back in the **Cloud Shell** window, type this with **your** IP and press Enter:
   ```
   ssh ubuntu@129.153.12.34
   ```
   If it asks *"Are you sure you want to continue connecting?"*, type `yes` and press Enter. When you see `ubuntu@penny-scanner:~$`, you're on your server. (If it says "connection refused", wait one more minute and try again.)
2. Paste this and press Enter:
   ```
   git clone https://github.com/loganrex8-design/penny-alert-bot.git && cd penny-alert-bot && bash deploy/install.sh
   ```
3. After a minute or two it asks for your **Discord webhook URL**, **Alpaca Key ID** and **Alpaca Secret Key**, one at a time. Paste each and press Enter. **Nothing shows on screen while you paste. That's normal**, it hides secrets. (Use the same values you put in GitHub. You can copy them again from Discord and Alpaca if needed. GitHub never shows saved secrets.)
4. You should get **"✅ Penny scanner test message"** in Discord, and the script finishes with "Done! The scanner is running."

You can close the browser tab now. The server keeps running on its own.

**Then tell Claude it's running**, so the GitHub price scan gets turned off (otherwise you'd get double price alerts).

---

## Good to know
- **Each market morning** you'll see "🟢 Scanner online ... every minute". That's how you know it's alive.
- **Oracle may reclaim "idle" free servers.** This bot uses very little power, so it could look idle. To prevent that, you can upgrade to **Pay As You Go** (☰ → Billing → Upgrade and Manage Payment). Always Free resources stay free after upgrading. Also set a **$1 budget alert** (☰ → Billing → Budgets) so any accidental charge is flagged right away. If you'd rather not, just watch for the daily "Scanner online" message.
- **To change settings or check on it later:** open Cloud Shell, run `ssh ubuntu@YOUR-IP`, then:
  - Watch the live log: `journalctl -u penny-scanner -f` (Ctrl+C to stop watching)
  - Change settings: `nano ~/penny-alert-bot/.env`, then `sudo systemctl restart penny-scanner`
  - Get the latest code: `cd ~/penny-alert-bot && bash deploy/update.sh`
- Settings you can put in `.env` are listed in [SETUP_GUIDE.md](SETUP_GUIDE.md#changing-settings). Halt alerts can be turned off with `HALT_ALERTS=false`.
