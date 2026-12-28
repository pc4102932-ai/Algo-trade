"""Read-only Upstox market data (no orders). Token comes from the environment
(GitHub secret UPSTOX_ANALYTICS_TOKEN) and is never printed or saved."""
from __future__ import annotations

import gzip
import json
import os
import time
from datetime import date, datetime
from zoneinfo import ZoneInfo

import requests

from .engine import Candle

IST = ZoneInfo("Asia/Kolkata")
BASE = "https://api.upstox.com"
NSE_URL = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"


class TokenError(RuntimeError):
    pass


class DataError(RuntimeError):
    def __init__(self, status, text):
        super().__init__(f"Upstox HTTP {status}: {text}")
        self.status = status


class UpstoxData:
    def __init__(self, token: str | None = None, min_gap: float = 0.15):
        token = (token or os.environ.get("UPSTOX_ANALYTICS_TOKEN", "")).strip()
        if not token:
            raise TokenError("UPSTOX_ANALYTICS_TOKEN is not set.")
        self._min_gap = min_gap
        self._last = 0.0
        self._s = requests.Session()
        self._s.headers.update({"Accept": "application/json",
                                "Authorization": f"Bearer {token}"})

    def __repr__(self):
        return "UpstoxData(token=***)"

    # -- plumbing ---------------------------------------------------------
    def _get(self, url: str, retries: int = 3):
        last = "unknown error"
        for attempt in range(retries):
            wait = self._min_gap - (time.time() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.time()
            try:
                r = self._s.get(url, timeout=25)
            except requests.RequestException as e:
                last = f"network error ({type(e).__name__})"
                time.sleep(1 + attempt)
                continue
            if r.status_code == 200:
                return r.json()
            if r.status_code in (401, 403):
                raise TokenError(f"Upstox rejected the token (HTTP {r.status_code}). "
                                 "It may be revoked or expired.")
            if r.status_code == 429 or r.status_code >= 500:
                last = f"HTTP {r.status_code}"
                time.sleep(2 * (attempt + 1))
                continue
            raise DataError(r.status_code, r.text[:200])
        raise DataError(0, last)

    # -- instruments -----------------------------------------------------
    def load_options(self, underlying: str = "NIFTY") -> list[dict]:
        """All CE/PE contracts of one underlying from Upstox's public file."""
        r = requests.get(NSE_URL, timeout=180)
        r.raise_for_status()
        rows = json.loads(gzip.decompress(r.content))
        out = []
        for x in rows:
            if x.get("segment") != "NSE_FO":
                continue
            if x.get("instrument_type") not in ("CE", "PE"):
                continue
            if str(x.get("underlying_symbol", "")).upper() != underlying.upper():
                continue
            exp = x.get("expiry")
            if exp is None:
                continue
            exp_d = (datetime.fromtimestamp(exp / 1000, IST).date()
                     if isinstance(exp, (int, float)) else date.fromisoformat(str(exp)[:10]))
            out.append({"key": x["instrument_key"], "symbol": x.get("trading_symbol", ""),
                        "type": x["instrument_type"], "strike": float(x["strike_price"]),
                        "expiry": exp_d, "lot_size": int(x.get("lot_size") or 0)})
        return out

    # -- candles ---------------------------------------------------------
    def candles(self, key: str, day: date) -> list[Candle]:
        """1-minute candles of one trading day, oldest first (empty if none)."""
        enc = key.replace("|", "%7C").replace(" ", "%20")
        today = datetime.now(IST).date()
        if day == today:
            url = f"{BASE}/v3/historical-candle/intraday/{enc}/minutes/1"
        else:
            d = day.isoformat()
            url = f"{BASE}/v3/historical-candle/{enc}/minutes/1/{d}/{d}"
        try:
            data = self._get(url)
        except DataError as e:
            if e.status == 400:  # unknown / expired instrument or bad date
                return []
            raise
        raw = (data or {}).get("data", {}).get("candles", []) or []
        out = []
        for c in raw:
            ts = datetime.fromisoformat(c[0]).astimezone(IST)
            if ts.date() == day:
                out.append(Candle(ts, float(c[1]), float(c[2]), float(c[3]), float(c[4])))
        out.sort(key=lambda c: c.ts)
        return out
