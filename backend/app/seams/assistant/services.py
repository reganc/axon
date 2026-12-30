"""services.py — what the assistant borrows instead of rebuilding.

llm-app already owns the fleet hub, the approval gate, the morning briefing and
the saved library, so these are thin clients for it. An approval still happens on
the user's phone: nothing here can approve anything. Web search asks the shared
SearXNG directly (the gateway's search endpoint mixes in fixed news sites and
stores every page it reads, which is wrong for a child and slow for a voice).
"""

from __future__ import annotations

import json
from urllib.parse import urlsplit

import httpx

from ...config import Settings, get_settings


class ServiceError(Exception):
    """A service couldn't answer; the text is safe to say out loud."""


class Services:
    def __init__(
        self, settings: Settings | None = None, client: httpx.AsyncClient | None = None
    ) -> None:
        self._s = settings or get_settings()
        self._http = client or httpx.AsyncClient(timeout=20.0)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _json(self, what: str, method: str, url: str, **kw) -> dict:
        try:
            r = await self._http.request(method, url, **kw)
            r.raise_for_status()
            return r.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ServiceError(f"{what} isn't responding right now.") from exc

    # -- web ------------------------------------------------------------------
    async def web_search(self, query: str, *, strict: bool) -> str:
        data = await self._json(
            "Web search",
            "GET",
            f"{self._s.searxng_url.rstrip('/')}/search",
            params={
                "q": query,
                "format": "json",
                "language": "en",
                "safesearch": 2 if strict else 1,
            },
        )
        lines = [
            str(a.get("answer", a) if isinstance(a, dict) else a)
            for a in data.get("answers", [])[:2]
        ]
        for r in data.get("results", [])[:6]:
            site = urlsplit(r.get("url", "")).hostname or "?"
            date = f", {r['publishedDate'][:10]}" if r.get("publishedDate") else ""
            lines.append(
                f"- {r.get('title', '')} ({site}{date}): {r.get('content', '')}"
            )
        if not lines:
            raise ServiceError("The web search found nothing.")
        return "\n".join(lines)

    async def weather(self, day: str) -> str:
        s = self._s
        if s.home_latitude is None or s.home_longitude is None:
            raise ServiceError(
                "Weather needs the home location set (AXON_HOME_LATITUDE and LONGITUDE)."
            )
        data = await self._json(
            "The weather service",
            "GET",
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": s.home_latitude,
                "longitude": s.home_longitude,
                "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m",
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,"
                "precipitation_probability_max",
                "temperature_unit": "fahrenheit",
                "wind_speed_unit": "mph",
                "timezone": s.home_timezone,
                "forecast_days": 7,
            },
        )
        now, daily = data["current"], data["daily"]
        rows = [
            f"{date}: {_SKY.get(code, 'mixed')}, high {hi:.0f}, low {lo:.0f}, "
            f"rain chance {rain}%"
            for date, code, hi, lo, rain in zip(
                daily["time"],
                daily["weather_code"],
                daily["temperature_2m_max"],
                daily["temperature_2m_min"],
                daily["precipitation_probability_max"],
                strict=True,
            )
        ]
        return (
            f"Asked about: {day}. Now: {now['temperature_2m']:.0f}°F, feels like "
            f"{now['apparent_temperature']:.0f}, {_SKY.get(now['weather_code'], 'mixed')}, "
            f"wind {now['wind_speed_10m']:.0f} mph.\n" + "\n".join(rows)
        )

    # -- llm-app --------------------------------------------------------------
    @property
    def _gateway(self) -> str:
        return self._s.llm_base_url.rstrip("/").removesuffix("/v1")

    @property
    def _auth(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._s.llm_api_key}"}

    async def briefing(self) -> str:
        data = await self._json(
            "The briefing",
            "POST",
            f"{self._gateway}/v1/briefing/preview",
            headers=self._auth,
        )
        return data.get("text") or "Nothing to report."

    async def phone(self, text: str) -> None:
        """A message to the user's own Telegram chat, from llm-app's bot."""
        await self._json(
            "Telegram",
            "POST",
            f"{self._gateway}/v1/notify/telegram/send",
            headers=self._auth,
            json={"text": text[:1000]},
        )

    async def library_search(self, query: str) -> str:
        data = await self._json(
            "Your library",
            "GET",
            f"{self._gateway}/v1/memory/search",
            headers=self._auth,
            params={"q": query, "top_k": 5},
        )
        rows = [
            f"- {r.get('title') or 'Untitled'}: {r.get('text', '')[:700]}"
            for r in data.get("results", [])
        ]
        if not rows:
            raise ServiceError("Nothing in your library matches that.")
        return "\n".join(rows)

    async def fleet(self, tool: str, arguments: dict | None = None) -> str:
        """One tool of llm-app's hub, over its MCP endpoint."""
        data = await self._json(
            "The app hub",
            "POST",
            f"{self._gateway}/mcp",
            headers=self._auth,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": tool, "arguments": arguments or {}},
            },
        )
        result = data.get("result") or {}
        text = "\n".join(c.get("text", "") for c in result.get("content", []))
        if "error" in data or result.get("isError"):
            raise ServiceError(text or "The app hub refused that.")
        return text

    async def fleet_summary(self) -> str:
        """fleet_status, reduced to what is worth saying."""
        apps = json.loads(await self.fleet("fleet_status")).get("apps", [])
        lines, fine = [], []
        for a in apps:
            down = "NOT RESPONDING. " if a.get("up") is False else ""
            notes = "; ".join(
                i["title"] for i in a.get("items", []) if i.get("severity") != "info"
            )
            if down or notes:
                lines.append(f"- {a['title']}: {down}{notes}")
            else:
                fine.append(a["title"])
        # By name, so a question about one app can be answered.
        return "\n".join(
            [*lines, f"No problems reported: {', '.join(fine) or 'none'}."]
        )


# WMO weather codes, as Open-Meteo reports them.
_SKY = {
    0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "overcast",
    45: "fog", 48: "freezing fog", 51: "light drizzle", 53: "drizzle",
    55: "heavy drizzle", 56: "freezing drizzle", 57: "freezing drizzle",
    61: "light rain", 63: "rain", 65: "heavy rain", 66: "freezing rain",
    67: "freezing rain", 71: "light snow", 73: "snow", 75: "heavy snow",
    77: "snow grains", 80: "light showers", 81: "showers", 82: "heavy showers",
    85: "snow showers", 86: "heavy snow showers", 95: "thunderstorms",
    96: "thunderstorms with hail", 99: "thunderstorms with hail",
}  # fmt: skip
