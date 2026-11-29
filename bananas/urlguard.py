"""Claude Code hook for task sessions: lets WebFetch open public web pages only.

Claude Code runs this before every WebFetch and passes the tool call as JSON on stdin. A link to this
PC or the local network (the dashboard, a router, a NAS) is refused, so a web page can't steer Bananas
into reading something private. Exit code 2 tells Claude Code to block the call and show the reason.

Standard library only: Claude Code starts it as a plain script, outside the app.
"""

from __future__ import annotations

import ipaddress
import json
import socket
import sys
import urllib.parse


def refusal(url: str) -> str | None:
    """Why this URL may not be fetched, or None when it is a public http(s) page."""
    try:
        parts = urllib.parse.urlsplit(url.strip())
    except ValueError:
        return "That isn't a valid link."
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return "Only http:// and https:// links can be opened."
    if parts.username or parts.password:
        return "Links with a username or password aren't allowed."
    host = parts.hostname.rstrip(".").lower()
    if host == "localhost" or host.endswith((".localhost", ".local", ".lan", ".home", ".internal")):
        return "Links to this PC or the local network aren't allowed."
    try:
        infos = socket.getaddrinfo(host, parts.port or (443 if parts.scheme == "https" else 80))
    except (socket.gaierror, UnicodeError, ValueError):
        return None   # can't be resolved here either, so WebFetch will just fail on its own
    for info in infos:
        ip = ipaddress.ip_address(str(info[4][0]).split("%")[0])
        if not ip.is_global or ip.is_multicast:
            return "Links to this PC or the local network aren't allowed."
    return None


def main() -> int:
    try:
        call = json.load(sys.stdin)
    except ValueError:
        print("Bananas couldn't read the WebFetch call, so it was blocked.", file=sys.stderr)
        return 2
    url = str((call.get("tool_input") or {}).get("url") or "")
    reason = refusal(url)
    if reason:
        print(reason, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
