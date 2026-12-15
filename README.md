# Penny Stock Alert Bot

Free Discord alerts for small-cap stocks:

- **Price scan** (`alertbot/quickscan.py`), run by GitHub Actions every 5 minutes in market hours: +15/+20/+40% moves, sudden jumps and heavy volume on stocks priced $0.20 to $5.
- **Real-time scanner** (`alertbot/scanner.py`), for a free Oracle Cloud server: checks every minute, with halt alerts, catalyst/dilution tags and the weekly scorecard. Browser-only setup: [ORACLE_SETUP.md](ORACLE_SETUP.md).
- **Scheduled checks** (`alertbot/checks.py`), run by GitHub Actions every 15 minutes on weekdays: SEC 8-K/6-K filings, news headlines, and new federal contracts won by public companies.

**Start here: [QUICK_START.md](QUICK_START.md)** (GitHub only, ~15 minutes). The optional Oracle server setup is in [SETUP_GUIDE.md](SETUP_GUIDE.md).

Secrets (webhook URL, API keys) are never stored in this code. They come from GitHub Secrets and from a private `.env` file on the server.

Run the offline tests: `python -m unittest discover -s tests`

Alerts are signals, not predictions. Not financial advice.
