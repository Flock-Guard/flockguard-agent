"""Open-Meteo API (free, no key): hourly outside temperature, humidity, wind, rain."""
from __future__ import annotations

import time

URL = "https://api.open-meteo.com/v1/forecast"


class OpenMeteo:
    def __init__(self, lat: float, lon: float, cache_s: int = 1800):
        self.lat, self.lon, self.cache_s = lat, lon, cache_s
        self._cache: tuple[float, list[dict]] | None = None

    def forecast(self, hours: int = 72) -> list[dict]:
        if self._cache and time.time() - self._cache[0] < min(self.cache_s, 900):   # stay within the hour
            return self._cache[1][:hours]
        import httpx

        r = httpx.get(URL, timeout=15, params={
            # forecast_hours starts at the current hour; forecast_days started at midnight, so "now" was
            # midnight's weather and "the next 12 h" in the evening were the past (fixed 14 Dec)
            "latitude": self.lat, "longitude": self.lon, "forecast_hours": 72, "timezone": "auto",
            "hourly": "temperature_2m,relative_humidity_2m,wind_speed_10m,precipitation",
        })
        r.raise_for_status()
        h = r.json()["hourly"]
        rows = [{"time": t, "temp": tp, "rh": rh, "wind_kmh": w, "rain_mm": p}
                for t, tp, rh, w, p in zip(h["time"], h["temperature_2m"], h["relative_humidity_2m"],
                                           h["wind_speed_10m"], h["precipitation"])]
        self._cache = (time.time(), rows)
        return rows[:hours]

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
