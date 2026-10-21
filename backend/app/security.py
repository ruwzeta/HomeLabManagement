"""
Guards against other websites driving HomeOrch through the user's browser.

HomeOrch holds the Docker socket and SSH access to every node, so a page on any site the
user visits must not be able to reach it:

* Cross-site requests: browsers send an ``Origin`` header on every non-GET request, and
  on cross-origin fetches. Only HomeOrch's own origin, origins listed in
  HOMEORCH_CORS_ORIGINS, and loopback origins (the Vite dev server) are accepted.
  Cross-site GETs (an <img> or link) carry no Origin, but do carry
  ``Sec-Fetch-Site``; some GET routes start work (deploy streams), so those are refused too.
* DNS rebinding: an attacker's domain can be re-pointed at a LAN address so the browser
  treats HomeOrch as same-origin. Such requests carry the attacker's name in ``Host``, so
  without an API token only IP addresses, single-label names and home-network suffixes
  (plus HOMEORCH_ALLOWED_HOSTS) are accepted. With a token set, rebinding gains nothing:
  the attacker's origin never sees the token.
"""
import ipaddress
from typing import Iterable, Optional
from urllib.parse import urlsplit

LOCAL_SUFFIXES = (".local", ".lan", ".home", ".home.arpa", ".internal", ".localdomain", ".localhost")


def host_name(value: str) -> str:
    """'Example.lan:8000' -> 'example.lan', '[::1]:8000' -> '::1'."""
    value = (value or "").strip().lower()
    if value.startswith("["):
        return value[1:].split("]", 1)[0]
    if value.count(":") == 1:
        value = value.split(":", 1)[0]
    return value.rstrip(".")


def _is_ip(name: str) -> bool:
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return False


def is_loopback(name: str) -> bool:
    if name == "localhost" or name.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


def is_trusted_host(host_header: str, extra: Iterable[str] = ()) -> bool:
    """True for names a DNS-rebinding attacker can't point at: IP literals, single-label
    names (donnas-pc), home-network suffixes, and names the admin listed."""
    name = host_name(host_header)
    if not name:
        return False
    if _is_ip(name) or "." not in name or name.endswith(LOCAL_SUFFIXES):
        return True
    return name in {host_name(h) for h in extra}


def origin_allowed(origin: str, host_header: str, cors_origins: Iterable[str]) -> bool:
    cors = [o.rstrip("/") for o in cors_origins]
    if "*" in cors:
        return True
    origin = origin.strip().rstrip("/")
    if origin in cors:
        return True
    parts = urlsplit(origin)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return False  # includes the opaque "null" origin of sandboxed frames and file:// pages
    if parts.netloc.lower() == (host_header or "").strip().lower():
        return True  # same origin
    return is_loopback(host_name(parts.netloc))


def browser_request_error(origin: Optional[str], host_header: str, cors_origins: Iterable[str],
                          allowed_hosts: Iterable[str], token_required: bool,
                          fetch_site: Optional[str] = None) -> Optional[str]:
    """Why a request must be refused, or None when it's fine."""
    if origin is not None and not origin_allowed(origin, host_header, cors_origins):
        return f"Cross-site request from {origin} refused. Add it to HOMEORCH_CORS_ORIGINS if you trust it."
    if origin is None and (fetch_site or "").lower() in ("cross-site", "same-site"):
        return "Cross-site request refused. Open HomeOrch directly instead of following a link from another site."
    if not token_required and not is_trusted_host(host_header, allowed_hosts):
        return (f"Host {host_name(host_header)!r} is not trusted. Add it to HOMEORCH_ALLOWED_HOSTS, "
                "or set HOMEORCH_API_TOKEN.")
    return None
