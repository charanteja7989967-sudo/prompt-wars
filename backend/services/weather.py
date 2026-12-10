from __future__ import annotations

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


async def fetch_bengaluru_weather(
    lat: float = 12.9716,
    lng: float = 77.5946,
) -> WeatherStatus:
    """Fetch live Bengaluru weather from Open-Meteo API."""
    params = {
        "latitude": lat,
        "longitude": lng,
        "current": "temperature_2m,precipitation,rain,weather_code,wind_speed_10m",
        "timezone": "Asia/Kolkata",
    }
    async with httpx.AsyncClient(timeout=8.0) as client:
        resp = await client.get(OPEN_METEO_URL, params=params)
        resp.raise_for_status()
        data = resp.json()

    cur = data.get("current", {})
    code = cur.get("weather_code")
    desc = WMO_CODES.get(code, f"Weather code {code}")
    temp = cur.get("temperature_2m")
    precip = cur.get("precipitation", 0.0)
    rain = cur.get("rain", 0.0)
    wind = cur.get("wind_speed_10m")

    return WeatherStatus(
        location="Bengaluru",
        lat=lat,
        lng=lng,
        temperature_c=temp,
        precipitation_mm=precip,
        rain_mm=rain,
        wind_speed_kmh=wind,
        weather_code=code,
        summary=f"{desc}, {temp}°C, rain {rain}mm, wind {wind} km/h",
        fetched_at=utc_now_iso(),
    )
