"""Open-Meteo API (free, no key): hourly outside temperature, humidity, wind, rain."""
from __future__ import annotations

import datetime as dt
import time

STALE_OK_S = 6 * 3600     # weak network: keep using the last forecast this long (the rest of it is still ahead)
RETRY_AFTER_S = 120       # after a failure, don't wait 10 s on every call: try the internet again in 2 min

URL = "https://api.open-meteo.com/v1/forecast"


class OpenMeteo:
    def __init__(self, lat: float, lon: float, cache_s: int = 1800):
        self.lat, self.lon, self.cache_s = lat, lon, cache_s
        self._cache: tuple[float, list[dict]] | None = None
        self.last_ok: float | None = None        # when Open-Meteo last answered
        self.last_error: str | None = None       # why the last try failed (None after a success)
        self.using_stale = False                 # the agent is getting the last good forecast
        self._next_try = 0.0

    def forecast(self, hours: int = 72) -> list[dict]:
        if self._cache and time.time() - self._cache[0] < min(self.cache_s, 900):   # stay within the hour
            return self._cache[1][:hours]
        try:
            if time.time() < self._next_try:
                raise ConnectionError(self.last_error or "waiting before the next try")
            rows = self._fetch()
        except Exception as e:  # noqa: BLE001  weak or no internet: the last forecast is still mostly ahead
            if time.time() >= self._next_try:
                self.last_error = type(e).__name__
                self._next_try = time.time() + RETRY_AFTER_S
            if self._cache and time.time() - self._cache[0] < STALE_OK_S:
                hour = dt.datetime.now().strftime("%Y-%m-%dT%H:00")
                ahead = [r for r in self._cache[1] if str(r["time"]) >= hour]
                if ahead:
                    self.using_stale = True
                    return [{**r, "stale": True} for r in ahead[:hours]]
            raise
        self._cache = (time.time(), rows)
        self.last_ok, self.last_error, self.using_stale = time.time(), None, False
        return rows[:hours]

    def _fetch(self) -> list[dict]:
        import httpx

        r = httpx.get(URL, timeout=10, params={
            # forecast_hours starts at the current hour; forecast_days started at midnight, so "now" was
            # midnight's weather and "the next 12 h" in the evening were the past (fixed 14 Dec)
            "latitude": self.lat, "longitude": self.lon, "forecast_hours": 72, "timezone": "auto",
            "hourly": "temperature_2m,relative_humidity_2m,wind_speed_10m,precipitation,wind_direction_10m",
        })
        r.raise_for_status()
        h = r.json()["hourly"]
        dirs = h.get("wind_direction_10m") or [None] * len(h["time"])   # degrees the wind comes FROM
        rows = [{"time": t, "temp": tp, "rh": rh, "wind_kmh": w, "rain_mm": p, "wind_dir": d}
                for t, tp, rh, w, p, d in zip(h["time"], h["temperature_2m"], h["relative_humidity_2m"],
                                              h["wind_speed_10m"], h["precipitation"], dirs)]
        return rows

    def now(self) -> dict | None:
        try:
            return self.forecast(1)[0]
        except Exception:
            return None


class FixedWeather:
    """Offline stand-in for tests and demos."""

    def __init__(self, temp: float = 24.0, wind_kmh: float = 10.0, rain_mm: float = 0.0, rh: float = 50.0):
        self.row = {"time": "now", "temp": temp, "rh": rh, "wind_kmh": wind_kmh, "rain_mm": rain_mm}

    def forecast(self, hours: int = 72) -> list[dict]:
        return [dict(self.row) for _ in range(hours)]

    def now(self) -> dict:
        return dict(self.row)
