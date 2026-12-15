"""Small client for Alpaca's free market data (IEX feed)."""
import logging
import re
import time
from collections import deque

import requests

from . import config

log = logging.getLogger(__name__)

SNAPSHOT_CHUNK = 100  # symbols per request
VALID_SYMBOL = re.compile(r"^[A-Z]{1,5}(\.[A-Z])?$")


class RateLimiter:
    """Keeps us under Alpaca's free limit of 200 requests per minute (we aim for 170)."""

    def __init__(self, per_minute=170):
        self.per_minute = per_minute
        self.calls = deque()

    def wait(self):
        now = time.monotonic()
        while self.calls and now - self.calls[0] > 60:
            self.calls.popleft()
        if len(self.calls) >= self.per_minute:
            time.sleep(60 - (now - self.calls[0]) + 0.1)
        self.calls.append(time.monotonic())


class Alpaca:
    def __init__(self, key=None, secret=None, session=None):
        self.key = key or config.ALPACA_API_KEY
        self.secret = secret or config.ALPACA_API_SECRET
        if not self.key or not self.secret:
            raise RuntimeError("ALPACA_API_KEY and ALPACA_API_SECRET must be set")
        self.http = session or requests.Session()
        self.http.headers.update({"APCA-API-KEY-ID": self.key, "APCA-API-SECRET-KEY": self.secret})
        self.limiter = RateLimiter()

    def _get(self, url, params=None):
        for attempt in range(4):
            self.limiter.wait()
            try:
                r = self.http.get(url, params=params, timeout=20)
            except requests.RequestException as exc:
                log.warning("Alpaca request failed (%s), retrying", type(exc).__name__)
                time.sleep(3 * (attempt + 1))
                continue
            if r.status_code == 429:
                time.sleep(10)
                continue
            if r.status_code in (401, 403):
                raise RuntimeError(f"Alpaca rejected the API keys (HTTP {r.status_code}). Check ALPACA_API_KEY/SECRET.")
            if r.status_code >= 500:
                time.sleep(3 * (attempt + 1))
                continue
            r.raise_for_status()
            return r.json()
        raise RuntimeError(f"Alpaca request kept failing: {url}")

    # --- trading API (account info, works with a free paper account) ---
    def clock(self):
        return self._get(f"{config.ALPACA_TRADING_URL}/v2/clock")

    def assets(self):
        return self._get(
            f"{config.ALPACA_TRADING_URL}/v2/assets",
            {"status": "active", "asset_class": "us_equity"},
        )

    # --- market data API ---
    def snapshots(self, symbols):
        """Return {symbol: snapshot} for many symbols, using the free IEX feed."""
        out = {}
        symbols = list(symbols)
        # Alpaca rejects a whole request if one symbol is unknown (e.g. preferred shares like "ICR-PA"),
        # so skip obviously unsupported symbols and drop any others Alpaca names as invalid.
        symbols = [x for x in symbols if VALID_SYMBOL.match(x)]
        for i in range(0, len(symbols), SNAPSHOT_CHUNK):
            chunk = symbols[i : i + SNAPSHOT_CHUNK]
            data = None
            while chunk:
                try:
                    data = self._get(
                        f"{config.ALPACA_DATA_URL}/v2/stocks/snapshots",
                        {"symbols": ",".join(chunk), "feed": "iex"},
                    )
                    break
                except requests.HTTPError as exc:
                    bad = re.search(r"invalid symbol: ([^\s\"']+)", getattr(exc.response, "text", "") or "")
                    if not bad or bad.group(1) not in chunk:
                        raise
                    chunk = [x for x in chunk if x != bad.group(1)]
            if data is None:
                continue
            # Older API versions wrap results in "snapshots"
            if isinstance(data, dict) and "snapshots" in data and isinstance(data["snapshots"], dict):
                data = data["snapshots"]
            for sym, snap in (data or {}).items():
                if snap:
                    out[sym] = snap
        return out

    def news(self, start_iso, limit=50):
        """News articles published since start_iso (newest first), following pages up to 300 items."""
        items, token = [], None
        for _ in range(6):
            params = {"start": start_iso, "limit": limit, "sort": "desc"}
            if token:
                params["page_token"] = token
            data = self._get(f"{config.ALPACA_DATA_URL}/v1beta1/news", params)
            items.extend(data.get("news", []))
            token = data.get("next_page_token")
            if not token:
                break
        return items


def last_price(snap):
    """Best available current price from a snapshot."""
    for key, field in (("latestTrade", "p"), ("minuteBar", "c"), ("dailyBar", "c"), ("prevDailyBar", "c")):
        val = (snap.get(key) or {}).get(field)
        if val:
            return float(val)
    return None


def prev_close(snap):
    val = (snap.get("prevDailyBar") or {}).get("c")
    return float(val) if val else None


def in_price_range(price, lo=None, hi=None):
    lo = config.MIN_PRICE if lo is None else lo
    hi = config.MAX_PRICE if hi is None else hi
    return price is not None and lo <= price <= hi
