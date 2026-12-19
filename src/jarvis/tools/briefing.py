"""Live weather and morning briefing (zero API key required, OpenUltron-inspired)."""

from __future__ import annotations

from urllib.parse import quote_plus

import httpx

from jarvis.tools.system import get_system_snapshot


async def get_weather(city: str = "") -> str:
    """Fetch concise current weather from wttr.in JSON API (no API key)."""
    loc = quote_plus(city.strip()) if city.strip() else ""
    url = f"https://wttr.in/{loc}?format=j1"
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=8.0) as client:
            resp = await client.get(url, headers={"User-Agent": "JARVIS-Assistant/1.0"})
            if resp.status_code != 200:
                return f"Weather lookup failed (HTTP {resp.status_code})."
            data = resp.json()
        cur = (data.get("current_condition") or [{}])[0]
        area = (data.get("nearest_area") or [{}])[0]
        place = (
            ((area.get("areaName") or [{}])[0].get("value") or city or "Your location")
            + ", "
            + ((area.get("country") or [{}])[0].get("value") or "")
        ).strip(", ")
        temp_c = cur.get("temp_C", "?")
        feels = cur.get("FeelsLikeC", "?")
        desc = ((cur.get("weatherDesc") or [{}])[0].get("value") or "Unknown").strip()
        humidity = cur.get("humidity", "?")
        wind = cur.get("windspeedKmph", "?")
        return f"Weather — {place}: {desc}, {temp_c}°C (feels {feels}°C), humidity {humidity}%, wind {wind} km/h."
    except Exception as exc:
        return f"Weather unavailable: {type(exc).__name__}"


async def build_briefing(city: str = "", pending_reminders: int = 0) -> str:
    snap = get_system_snapshot(check_network=True)
    weather = await get_weather(city)
    return (
        "JARVIS Daily Briefing\n"
        f"  • {weather}\n"
        f"  • System: CPU {snap.cpu_percent:.0f}%, RAM {snap.ram_used_gb:.1f}/{snap.ram_total_gb:.1f} GiB, "
        f"Disk {snap.disk_used_gb:.0f}/{snap.disk_total_gb:.0f} GiB\n"
        f"  • Network: {'ONLINE' if snap.net_online else 'OFFLINE'}\n"
        f"  • Pending Reminders: {pending_reminders}"
    )
