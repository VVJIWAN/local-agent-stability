#!/usr/bin/env python3
"""Send a short message to a Discord webhook.

The URL is read from ~/.config/discord-notify/webhook_url and is never printed.
A failed notification returns False and never raises, so it cannot stop an experiment.

  notify_discord.py "message"
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

WEBHOOK_FILE = Path.home() / ".config" / "discord-notify" / "webhook_url"


def send(message: str) -> bool:
    try:
        url = WEBHOOK_FILE.read_text(encoding="utf-8").strip()
        parts = urlparse(url)
        if parts.scheme != "https" or parts.hostname not in ("discord.com", "discordapp.com") \
                or not parts.path.startswith("/api/webhooks/"):
            print("discord: webhook_url does not hold a Discord webhook URL", file=sys.stderr)
            return False
        return post(url, message)
    except FileNotFoundError:
        print("discord: ~/.config/discord-notify/webhook_url not found", file=sys.stderr)
    except Exception as exc:  # the message may contain the URL, so print only the type
        print(f"discord: not sent ({type(exc).__name__})", file=sys.stderr)
    return False


def post(url: str, message: str) -> bool:
    body = json.dumps({"content": message[:1900], "allowed_mentions": {"parse": []}}).encode()
    req = urllib.request.Request(url, body, {"Content-Type": "application/json", "User-Agent": "experiment-notifier/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return 200 <= r.status < 300
    except urllib.error.HTTPError as exc:
        print(f"discord: not sent (HTTP {exc.code})", file=sys.stderr)
        return False


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    raise SystemExit(0 if send(sys.argv[1]) else 1)
