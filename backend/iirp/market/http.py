"""Measure actual HTTP calls separately from Yahoo adapter and local-cache time."""

import time
from functools import lru_cache
from urllib.parse import urlsplit

# curl_cffi's Timeout (and its subclasses) and Python's own deadline error.
TIMEOUTS = {"Timeout", "ConnectTimeout", "ReadTimeout", "TimeoutError"}
# Responses Yahoo gives by design, counted as requests but not as errors:
# fc.yahoo.com answers the cookie request for a crumb with 404.
EXPECTED = {("fc.yahoo.com", 404)}


class HttpTiming:
    """Times one session's requests and counts each toward ``source`` per day."""

    def __init__(self, session, source="yahoo"):
        self.session, self.source = session, source
        self.original_request = session.request
        session.request = self.request
        self.reset()

    def reset(self):
        self.seconds = 0.0
        self.count = 0
        self.observations = []

    def request(self, method, url, *args, **kwargs):
        started = time.perf_counter()
        response = status = None
        timeout = False
        try:
            response = self.original_request(method, url, *args, **kwargs)
            status = response.status_code
            return response
        except Exception as exc:
            timeout = type(exc).__name__ in TIMEOUTS
            raise
        finally:
            elapsed = time.perf_counter() - started
            host = urlsplit(url).hostname
            self.seconds += elapsed
            self.count += 1
            if len(self.observations) < 100:
                # Host only: cookies, query credentials and response bodies never
                # belong in diagnostic timing metadata.
                self.observations.append({"host": host, "status": status, "seconds": elapsed})
            self._record(host, status, response, timeout)

    def _record(self, host, status, response, timeout):
        """Adds one request to the day's count, outside the timed span."""
        from iirp.source_requests import record

        # curl_cffi reports the body bytes it received; streamed bodies are not read here.
        size = getattr(response, "download_size", 0) or 0
        record(self.source, status, size, timeout, expected=(host, status) in EXPECTED)

    def snapshot(self):
        return {"http_seconds": self.seconds, "http_requests": self.count,
                "http_observations": list(self.observations)}


@lru_cache(maxsize=1)
def timed_session():
    # yfinance documents passing a curl_cffi browser-impersonating session
    # through Ticker's public ``session`` parameter; curl_cffi is its own
    # dependency. No private yfinance module is used.
    from curl_cffi import requests

    return HttpTiming(requests.Session(impersonate="chrome"))
