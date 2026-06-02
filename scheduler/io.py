from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable, List

from .models import Bus, ChargerStation, Route, Scenario, Segment, Weights


def parse_time(value: str) -> int:
    hour, minute = value.split(":")
    return int(hour) * 60 + int(minute)


def format_time(minutes: int) -> str:
    day_offset, minute_of_day = divmod(minutes, 24 * 60)
    hour, minute = divmod(minute_of_day, 60)
    suffix = f" +{day_offset}d" if day_offset else ""
    return f"{hour:02d}:{minute:02d}{suffix}"


def load_scenario(path: str | Path) -> Scenario:
    scenario_path = Path(path)
    payload = json.loads(scenario_path.read_text())

    legacy_route = payload.get("route")
    network = payload.get("network", legacy_route)
    charging = payload["charging"]
    weights = payload.get("weights", {})
    routes = _load_routes(payload)

    return Scenario(
        id=payload["id"],
        name=payload["name"],
        description=payload.get("description", ""),
        routes=routes,
        segments=[
            Segment(
                from_stop=item["from"],
                to_stop=item["to"],
                distance_km=int(item["distance_km"]),
            )
            for item in network["segments"]
        ],
        speed_kmph=int(network["speed_kmph"]),
        battery_range_km=int(charging["battery_range_km"]),
        charge_minutes=int(charging["charge_minutes"]),
        chargers={
            station: ChargerStation(station=station, chargers=int(config["chargers"]))
            for station, config in charging["stations"].items()
        },
        weights=Weights(
            individual=float(weights.get("individual", 1.0)),
            operator=float(weights.get("operator", 1.0)),
            overall=float(weights.get("overall", 1.0)),
        ),
        buses=[
            Bus(
                id=item["id"],
                operator=item["operator"],
                route_id=item.get("route_id", item.get("direction")),
                departure_minutes=parse_time(item["departure"]),
            )
            for item in payload["buses"]
        ],
    )


def _load_routes(payload: dict) -> dict[str, Route]:
    if "routes" in payload:
        return {
            route_id: Route(
                id=route_id,
                name=config.get("name", route_id),
                stops=list(config["stops"]),
            )
            for route_id, config in payload["routes"].items()
        }

    route = payload["route"]
    stops = list(route["stops"])
    return {
        "BK": Route(id="BK", name=f"{stops[0]} -> {stops[-1]}", stops=stops),
        "KB": Route(id="KB", name=f"{stops[-1]} -> {stops[0]}", stops=list(reversed(stops))),
    }


def load_scenarios(paths: Iterable[str | Path]) -> List[Scenario]:
    return sorted((load_scenario(path) for path in paths), key=lambda item: item.id)
