from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Dict, List, Tuple


RouteId = str


@dataclass(frozen=True)
class Weights:
    individual: float = 1.0
    operator: float = 1.0
    overall: float = 1.0


@dataclass(frozen=True)
class Segment:
    from_stop: str
    to_stop: str
    distance_km: int


@dataclass(frozen=True)
class ChargerStation:
    station: str
    chargers: int = 1


@dataclass(frozen=True)
class Route:
    id: RouteId
    name: str
    stops: List[str]


@dataclass(frozen=True)
class Bus:
    id: str
    operator: str
    route_id: RouteId
    departure_minutes: int


@dataclass(frozen=True)
class Scenario:
    id: str
    name: str
    description: str
    routes: Dict[RouteId, Route]
    segments: List[Segment]
    speed_kmph: int
    battery_range_km: int
    charge_minutes: int
    chargers: Dict[str, ChargerStation]
    weights: Weights
    buses: List[Bus]

    def route_for(self, route_id: RouteId) -> List[str]:
        if route_id not in self.routes:
            raise ValueError(f"Unknown route: {route_id}")
        return list(self.routes[route_id].stops)

    def route_for_bus(self, bus: Bus) -> List[str]:
        return self.route_for(bus.route_id)

    def route_name(self, route_id: RouteId) -> str:
        if route_id not in self.routes:
            return route_id
        return self.routes[route_id].name

    def distance_km(self, from_stop: str, to_stop: str) -> int:
        for segment in self.segments:
            if segment.from_stop == from_stop and segment.to_stop == to_stop:
                return segment.distance_km
            if segment.from_stop == to_stop and segment.to_stop == from_stop:
                return segment.distance_km
        raise KeyError(f"No segment between {from_stop} and {to_stop}")

    def travel_minutes(self, distance_km: int) -> int:
        return round(distance_km / self.speed_kmph * 60)

    def charging_station_names(self) -> List[str]:
        return list(self.chargers.keys())

    def with_weights(self, weights: Weights) -> "Scenario":
        return replace(self, weights=weights)

    def with_routes(self, routes: Dict[RouteId, Route]) -> "Scenario":
        return replace(self, routes=routes)

    def with_segments(self, segments: List[Segment]) -> "Scenario":
        return replace(self, segments=segments)

    def with_chargers(self, chargers: Dict[str, ChargerStation]) -> "Scenario":
        return replace(self, chargers=chargers)

    def with_buses(self, buses: List[Bus]) -> "Scenario":
        return replace(self, buses=buses)


@dataclass(frozen=True)
class ChargePlan:
    stations: Tuple[str, ...]

    def label(self) -> str:
        return " -> ".join(self.stations)


@dataclass
class BusMetric:
    bus_id: str
    operator: str
    route_id: RouteId
    route_name: str
    departure_minutes: int
    arrival_minutes: int
    total_wait_minutes: int
    max_charge_wait_minutes: int
    trip_minutes: int
    charge_count: int
    plan: Tuple[str, ...]


@dataclass
class ScheduleResult:
    scenario: Scenario
    selected_plans: Dict[str, ChargePlan]
    bus_timelines: Dict[str, List[Dict[str, Any]]]
    station_schedules: Dict[str, List[Dict[str, Any]]]
    bus_metrics: Dict[str, BusMetric]
    metrics: Dict[str, float]
    score: float
    iterations: int
