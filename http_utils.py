"""One retry wrapper used by every outbound call, so failures are handled the same way everywhere."""
import logging
import random
import time

import requests

log = logging.getLogger("sps")
RETRY_STATUS = {429, 500, 502, 503, 504}


def request_with_retry(method, url, max_attempts=4, backoff=1.8, timeout=45, **kwargs):
    """Retries timeouts, connection errors, rate limits (429) and server errors (5xx).
    Client errors like 401 or 400 are returned immediately so the caller can see them."""
    last_error = None
    for attempt in range(1, max_attempts + 1):
        delay = (backoff ** attempt) + random.random()
        try:
            resp = requests.request(method, url, timeout=timeout, **kwargs)
            if resp.status_code not in RETRY_STATUS:
                return resp
            last_error = f"HTTP {resp.status_code}: {resp.text[:200]}"
            retry_after = resp.headers.get("Retry-After")
            if retry_after:
                try:
                    delay = max(delay, float(retry_after))
                except ValueError:
                    pass
        except (requests.Timeout, requests.ConnectionError) as exc:
            last_error = f"{type(exc).__name__}: {exc}"
        if attempt < max_attempts:
            log.warning("Attempt %s/%s failed for %s (%s). Retrying in %.1fs", attempt, max_attempts, url, last_error, delay)
            time.sleep(delay)
    raise RuntimeError(f"{method} {url} failed after {max_attempts} attempts: {last_error}")
