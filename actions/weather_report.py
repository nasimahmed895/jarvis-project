"""Weather report - real data (Phase 2 / P2-03).

The old tool opened a Google search in the browser and answered "Showing
the weather for X" without ever reading any weather: a success message with
no result. It now returns actual current conditions from Open-Meteo (free,
no key) through core.grounded, says plainly when only current conditions are
available for the requested time, and reports a failure as a failure.
"""


def weather_action(
    parameters: dict,
    player=None,
    session_memory=None,
) -> str:
    city = parameters.get("city")
    when = (parameters.get("time") or "today")
    if not isinstance(when, str):
        when = "today"
    when = when.strip() or "today"

    if city is not None and (not isinstance(city, str) or not city.strip()):
        city = None
    from core import grounded
    claim = grounded.weather(city.strip() if city else None)

    if claim.tag != "verified":
        from core.tool_result import failed
        msg = f"I could not get the weather: {claim.text}."
        _log(msg, player)
        return failed(msg)

    note = ""
    if when.lower() not in ("today", "now", "current", "currently", "right now"):
        note = (f" (These are CURRENT conditions; a forecast for '{when}' is not "
                f"available from this source.)")
    msg = f"Current weather — {claim.text} (source: Open-Meteo).{note}"
    _log(msg, player)
    if session_memory:
        try:
            session_memory.set_last_search(query=f"weather {city or ''} {when}", response=msg)
        except Exception:
            pass
    return msg


def _log(message: str, player=None) -> None:
    print(f"[Weather] {message}")
    if player:
        try:
            player.write_log(f"JARVIS: {message}")
        except Exception:
            pass


# ── Tool declaration (auto-discovered by core/action_loader.py) ──────────────
TOOL = {
    "name": "weather_report",
    "description": ("Current weather conditions for a city (real data from Open-Meteo: "
                    "condition, temperature, humidity, wind). Current conditions only."),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "city": {
                "type": "STRING",
                "description": "City name"
            }
        },
        "required": [
            "city"
        ]
    },
    "handler": weather_action,
}
