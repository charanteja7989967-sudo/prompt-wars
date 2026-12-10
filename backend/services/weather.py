from __future__ import annotations

import asyncio
from typing import Optional

import httpx

from backend.models import WeatherStatus, utc_now_iso

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"

WMO_CODES = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Depositing rime fog",
    51: "Light drizzle",
    53: "Moderate drizzle",
    55: "Dense drizzle",
    61: "Slight rain",
    63: "Moderate rain",
    65: "Heavy rain",
    80: "Slight rain showers",
    81: "Moderate rain showers",
    82: "Violent rain showers",
    95: "Thunderstorm",
    96: "Thunderstorm with hail",
    99: "Heavy thunderstorm with hail",
}


def build_weather_status(
    temperature_c: Optional[float],
    precipitation_mm: Optional[float],
    rain_mm: Optional[float],
    wind_speed_kmh: Optional[float],
    weather_code: Optional[int],
    lat: float = 12.9716,
    lng: float = 77.5946,
) -> WeatherStatus:
    """Build a normalized WeatherStatus from Open-Meteo current readings."""
    desc = WMO_CODES.get(weather_code, f"Weather code {weather_code}" if weather_code is not None else "Live weather")
    rain_val = 0.0 if rain_mm is None else float(rain_mm)
    precip_val = 0.0 if precipitation_mm is None else float(precipitation_mm)
    return WeatherStatus(
        location="Bengaluru",
        lat=lat,
        lng=lng,
        temperature_c=temperature_c,
        precipitation_mm=precip_val,
        rain_mm=rain_val,
        wind_speed_kmh=wind_speed_kmh,
        weather_code=weather_code,
        summary=f"{desc}, {temperature_c}°C, rain {rain_val}mm, wind {wind_speed_kmh} km/h",
        fetched_at=utc_now_iso(),
        unavailable=False,
    )


async def fetch_bengaluru_weather(
    lat: float = 12.9716,
    lng: float = 77.5946,
) -> WeatherStatus:
    """Fetch live Bengaluru weather from Open-Meteo API with 10s timeout and one retry."""
    params = {
        "latitude": lat,
        "longitude": lng,
        "current": "temperature_2m,precipitation,rain,weather_code,wind_speed_10m",
        "timezone": "Asia/Kolkata",
    }
    last_exc: Optional[Exception] = None
    for attempt in range(2):
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(OPEN_METEO_URL, params=params)
                resp.raise_for_status()
                data = resp.json()
            cur = data.get("current", {})
            return build_weather_status(
                temperature_c=cur.get("temperature_2m"),
                precipitation_mm=cur.get("precipitation", 0.0),
                rain_mm=cur.get("rain", 0.0),
                wind_speed_kmh=cur.get("wind_speed_10m"),
                weather_code=cur.get("weather_code"),
                lat=lat,
                lng=lng,
            )
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if attempt == 0:
                await asyncio.sleep(0.8)
    assert last_exc is not None
    raise last_exc
