"""Settings, read from environment variables.

Secrets (the Discord webhook and API keys) are NEVER written in the code.
On the Oracle server they live in a file called .env that only you can read.
On GitHub they live in the repository's "Secrets".
"""
import os


def _load_dotenv(path=".env"):
    """Read KEY=VALUE lines from a .env file, if one exists, without overriding real env vars."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            value = value.strip().strip('"').strip("'")
            os.environ.setdefault(key.strip(), value)


_load_dotenv(os.environ.get("ALERTBOT_ENV_FILE", ".env"))


def _str(name, default=""):
    return os.environ.get(name, "").strip() or default


def _float(name, default):
    raw = _str(name)
    return float(raw) if raw else float(default)


def _int(name, default):
    raw = _str(name)
    return int(float(raw)) if raw else int(default)


def _bool(name, default):
    raw = _str(name).lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "y", "on")


def _list(name, default):
    # An empty value (e.g. an unset GitHub variable) means "use the default"
    raw = _str(name) or default
    return [x.strip() for x in raw.split(",") if x.strip()]


# --- Secrets -----------------------------------------------------------------
DISCORD_WEBHOOK_URL = _str("DISCORD_WEBHOOK_URL")
# Optional: send news / filings / contracts to a different channel. Falls back to the main webhook.
DISCORD_WEBHOOK_URL_CHECKS = _str("DISCORD_WEBHOOK_URL_CHECKS") or DISCORD_WEBHOOK_URL
ALPACA_API_KEY = _str("ALPACA_API_KEY")
ALPACA_API_SECRET = _str("ALPACA_API_SECRET")
# The SEC asks every automated tool to identify itself, e.g. "PennyAlertBot yourname@example.com"
SEC_USER_AGENT = _str("SEC_USER_AGENT")

# --- Which stocks count as "penny / small cap" --------------------------------
MIN_PRICE = _float("MIN_PRICE", 0.20)
MAX_PRICE = _float("MAX_PRICE", 5.00)
SKIP_WARRANTS_UNITS_RIGHTS = _bool("SKIP_WARRANTS_UNITS_RIGHTS", True)
SKIP_FUNDS = _bool("SKIP_FUNDS", True)  # leveraged ETFs, ETNs, funds

# --- Real-time scanner triggers ----------------------------------------------
SCAN_INTERVAL_SECONDS = _int("SCAN_INTERVAL_SECONDS", 60)
# Alert once each time a stock crosses one of these % gains from yesterday's close.
PCT_CHANGE_LEVELS = sorted(float(x) for x in _list("PCT_CHANGE_LEVELS", "15,20,40"))
# Alert when one minute's volume is this many times the recent per-minute average...
VOLUME_SPIKE_MULTIPLIER = _float("VOLUME_SPIKE_MULTIPLIER", 5)
# ...and that minute has at least this many shares (IEX only sees a slice of volume, so keep it modest)...
MIN_SPIKE_VOLUME = _int("MIN_SPIKE_VOLUME", 5000)
# ...and the price is up at least this many % over the last ~5 minutes.
MIN_MOVE_PCT_5M = _float("MIN_MOVE_PCT_5M", 3)
# Don't repeat a volume-spike alert for the same stock within this many minutes.
ALERT_COOLDOWN_MINUTES = _int("ALERT_COOLDOWN_MINUTES", 30)
# Post a short "I'm alive" message each morning when the market opens.
DAILY_HEARTBEAT = _bool("DAILY_HEARTBEAT", True)

# --- Quick scan (GitHub Actions version of the scanner, runs every 5-15 minutes) ---
# Alert when a stock jumps this many % since the previous quick scan.
JUMP_PCT_SINCE_LAST = _float("JUMP_PCT_SINCE_LAST", 8)
# Alert when today's volume is this many times "normal" for this time of day (based on yesterday's volume)...
VOLUME_SURGE_MULTIPLIER = _float("VOLUME_SURGE_MULTIPLIER", 4)
# ...with at least this many shares traded today on IEX...
MIN_DAY_VOLUME = _int("MIN_DAY_VOLUME", 20000)
# ...and the stock up at least this many % today.
MIN_SURGE_PCT_TODAY = _float("MIN_SURGE_PCT_TODAY", 5)

# --- "Top picks" filters for the quick scan (aim: 10-20 price alerts a day) ---
MAX_PRICE_ALERTS_PER_DAY = _int("MAX_PRICE_ALERTS_PER_DAY", 20)
# Score = % up today (max 100) + 15 per doubling of volume vs normal + 25 if news/filing - 30 if dilution filing
MIN_SCORE = _float("MIN_SCORE", 50)
# Skip price alerts on stocks under this price (sub-$1 moves were mostly untradeable on day one)
PICK_MIN_PRICE = _float("PICK_MIN_PRICE", 1.00)
# Skip stocks with less than this many dollars traded today on IEX (IEX is only a few % of all volume)
MIN_IEX_DOLLAR_VOLUME = _float("MIN_IEX_DOLLAR_VOLUME", 25000)
# Only send halt alerts for stocks up at least this % today (or already alerted)
HALT_MIN_PCT_TODAY = _float("HALT_MIN_PCT_TODAY", 10)

# --- Scheduled checks (GitHub Actions) ---------------------------------------
FILING_FORMS = _list("FILING_FORMS", "8-K,6-K,S-1,S-1/A,F-1,S-3,F-3,424B3,424B4,424B5")
# Forms that usually mean the company is selling new shares (dilution). 8-K Item 3.02 counts too.
DILUTION_FORMS = _list("DILUTION_FORMS", "S-1,S-1/A,F-1,S-3,F-3,424B3,424B4,424B5")
# Show alerts for halts of stocks in your price range. Set false to turn halt alerts off.
HALT_ALERTS = _bool("HALT_ALERTS", True)
FILINGS_PENNY_ONLY = _bool("FILINGS_PENNY_ONLY", True)
NEWS_PENNY_ONLY = _bool("NEWS_PENNY_ONLY", True)
MIN_CONTRACT_USD = _float("MIN_CONTRACT_USD", 1_000_000)
CONTRACT_LOOKBACK_DAYS = _int("CONTRACT_LOOKBACK_DAYS", 7)
CONTRACTS_PENNY_ONLY = _bool("CONTRACTS_PENNY_ONLY", False)
# News and routine filings are only sent if they have a hot keyword or the stock is up this % today.
NEWS_MIN_PCT_TODAY = _float("NEWS_MIN_PCT_TODAY", 5)
# Most news/filing/contract alerts in one day (New York time).
MAX_CHECK_ALERTS_PER_DAY = _int("MAX_CHECK_ALERTS_PER_DAY", 20)
# Headlines containing these words get a "🔥 keyword" tag.
HOT_KEYWORDS = _list(
    "HOT_KEYWORDS",
    "contract,awarded,award,FDA,approval,merger,acquisition,acquire,partnership,"
    "buyback,Department of Defense,DoD,Army,Navy,Air Force,NASA,patent,uplisting",
)

# Where the server scanner reads catalyst/dilution notes found by the GitHub checks (public repo file).
GITHUB_REPO = _str("GITHUB_REPO", "loganrex8-design/penny-alert-bot")
NOTES_URL = _str("NOTES_URL", f"https://raw.githubusercontent.com/{GITHUB_REPO}/main/state/state.json")

ALPACA_DATA_URL = "https://data.alpaca.markets"
ALPACA_TRADING_URL = _str("ALPACA_TRADING_URL", "https://paper-api.alpaca.markets")
