"""
http_client.py: the one way to download anything.

One request at a time, a pause before each, long waits when the site says
"too many requests", and a page cache so nothing is downloaded twice.
"""
from __future__ import annotations

import hashlib
import logging
import random
import time
from typing import Optional

import requests

from config import CACHE_DIR, MAX_RETRIES, REQUEST_DELAY, RETRY_BASE, USER_AGENT

log = logging.getLogger(__name__)

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": USER_AGENT})

REFRESH_CACHE = False            # set by pipeline.py --refresh: download again
STATS = {"requests": 0, "cache_hits": 0}
_RETRY_STATUS = {429, 502, 503, 504}


class RateLimited(Exception):
    """The site keeps refusing us after all retries. Don't swallow it:
    the run must stop, and the next run resumes."""


def pace() -> None:
    """The pause before a request. Call it yourself only if you don't use get()/get_text()."""
    time.sleep(REQUEST_DELAY * (1 + random.random() * 0.5))


def _retry_after(r: Optional[requests.Response]) -> Optional[float]:
    try:
        return float(r.headers.get("Retry-After", "")) if r is not None else None
    except ValueError:
        return None


def get(url: str, timeout: int = 20, headers: Optional[dict] = None) -> requests.Response:
    """One polite GET. Raises RateLimited when the site still refuses after MAX_RETRIES."""
    why = ""
    for attempt in range(MAX_RETRIES + 1):
        pace()
        r = None
        try:
            STATS["requests"] += 1
            r = SESSION.get(url, timeout=timeout, headers=headers)
        except (requests.ConnectionError, requests.Timeout) as e:
            why = type(e).__name__
        else:
            if r.status_code not in _RETRY_STATUS:
                r.raise_for_status()
                ctype = r.headers.get("content-type", "text").lower()
                if "charset" not in ctype and "text" in ctype:
                    r.encoding = "utf-8"      # requests would guess Latin-1
                return r
            why = f"HTTP {r.status_code}"
        if attempt == MAX_RETRIES:
            break
        wait = _retry_after(r) or RETRY_BASE * 2 ** attempt
        log.warning(f"  {why} from {url.split('/')[2]}: waiting {wait:.0f} s "
                    f"(retry {attempt + 1}/{MAX_RETRIES})")
        time.sleep(wait)
    raise RateLimited(f"{why} from {url} after {MAX_RETRIES} retries")


def get_text(url: str, timeout: int = 20, cache: bool = False, headers: Optional[dict] = None) -> str:
    """Page text. cache=True: for pages that will not change any more (finished meets)."""
    path = CACHE_DIR / (hashlib.sha1(url.encode()).hexdigest() + ".html")
    if cache and not REFRESH_CACHE and path.exists():
        STATS["cache_hits"] += 1
        return path.read_text(encoding="utf-8")
    text = get(url, timeout, headers).text
    if cache:
        path.write_text(text, encoding="utf-8")
    return text
