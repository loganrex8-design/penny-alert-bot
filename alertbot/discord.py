"""Post messages to a Discord channel through a webhook."""
import logging
import time

import requests

log = logging.getLogger(__name__)

GREEN = 0x2ECC71
ORANGE = 0xE67E22
BLUE = 0x3498DB
PURPLE = 0x9B59B6
GREY = 0x95A5A6


def send(webhook_url, title, description="", fields=None, color=BLUE, url=None, footer=None, session=None):
    """Send one embed. Returns True on success. Never logs the webhook URL (it is a secret)."""
    if not webhook_url:
        log.error("No Discord webhook configured; message not sent: %s", title)
        return False
    embed = {"title": title[:256], "description": description[:4000], "color": color}
    if url:
        embed["url"] = url
    if fields:
        embed["fields"] = [
            {"name": str(n)[:256], "value": str(v)[:1024] or "-", "inline": inline}
            for n, v, inline in fields
        ][:25]
    if footer:
        embed["footer"] = {"text": footer[:2048]}
    payload = {"embeds": [embed], "allowed_mentions": {"parse": []}}

    http = session or requests
    for attempt in range(5):
        try:
            r = http.post(webhook_url, json=payload, timeout=15)
        except requests.RequestException as exc:
            log.warning("Discord post failed (%s), retrying", type(exc).__name__)
            time.sleep(2 * (attempt + 1))
            continue
        if r.status_code == 429:  # rate limited: Discord says how long to wait
            try:
                wait = float(r.json().get("retry_after", 2))
            except ValueError:
                wait = 2
            time.sleep(min(wait, 30) + 0.5)
            continue
        if r.status_code in (401, 403, 404):
            log.error("Discord rejected the webhook (HTTP %s). Was it deleted or mistyped?", r.status_code)
            return False
        if r.ok:
            time.sleep(0.4)  # stay well under Discord's ~5 messages / 2 seconds limit
            return True
        log.warning("Discord returned HTTP %s, retrying", r.status_code)
        time.sleep(2 * (attempt + 1))
    return False
