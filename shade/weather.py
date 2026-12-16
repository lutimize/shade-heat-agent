"""Hourly weather from Open-Meteo (forecast or archive), with a recorded fixture for offline demos.

Open-Meteo hourly `shortwave_radiation` is the mean of the preceding hour, so the value at
hour H is applied to the slot H-1..H.
"""
import json
import os
import urllib.parse
import urllib.request

VARS = "temperature_2m,relative_humidity_2m,shortwave_radiation,wind_speed_10m"
FIXTURE = os.path.join(os.path.dirname(__file__), "..", "data", "weather_dubai_marina_2026-08-12_13.json")


def fetch_open_meteo(lat, lon, start_date, end_date, archive=False, timeout=20):
    base = "https://archive-api.open-meteo.com/v1/archive" if archive else "https://api.open-meteo.com/v1/forecast"
    q = urllib.parse.urlencode({
        "latitude": lat, "longitude": lon, "hourly": VARS, "timezone": "Asia/Dubai",
        "start_date": start_date, "end_date": end_date,
    })
    with urllib.request.urlopen(f"{base}?{q}", timeout=timeout) as r:
        return json.load(r)


def load_fixture(path=FIXTURE):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def hourly_rows(payload):
    """List of dicts: time (YYYY-MM-DDTHH:MM local), temp_c, rh, sw_prev_hour, wind_kmh."""
    h = payload["hourly"]
    rows = []
    for i, t in enumerate(h["time"]):
        rows.append({
            "time": t,
            "temp_c": h["temperature_2m"][i],
            "rh": h["relative_humidity_2m"][i],
            "sw_prev_hour": h["shortwave_radiation"][i],
            "wind_kmh": h["wind_speed_10m"][i],
        })
    return rows
