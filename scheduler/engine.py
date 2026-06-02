from __future__ import annotations

import heapq
import itertools
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from statistics import mean, pstdev
from typing import Dict, Iterable, List, Tuple

from .models import Bus, BusMetric, ChargePlan, Scenario, ScheduleResult


@dataclass
class _BusState:
    bus: Bus
    route: List[str]
    plan: ChargePlan
    index: int = 0
    battery_km: int = 0
    plan_index: int = 0
    total_wait_minutes: int = 0
    max_charge_wait_minutes: int = 0
    charge_count: int = 0
    arrival_minutes: int | None = None
    timeline: List[dict] = field(default_factory=list)


@dataclass(frozen=True)
class _Event:
    time: int
    sequence: int
    event_type: str
    bus_id: str

    def heap_key(self) -> Tuple[int, int, str, str]:
        return (self.time, self.sequence, self.event_type, self.bus_id)


def route_distance(scenario: Scenario, route: List[str], start_index: int, end_index: int) -> int:
    distance = 0
    for index in range(start_index, end_index):
        distance += scenario.distance_km(route[index], route[index + 1])
    return distance


def generate_charge_plans(scenario: Scenario, route_id: str) -> List[ChargePlan]:
    route = scenario.route_for(route_id)
    station_indexes = [
        index
        for index, stop in enumerate(route)
        if index not in (0, len(route) - 1) and stop in scenario.chargers
    ]

    plans: List[ChargePlan] = []
    for size in range(len(station_indexes) + 1):
        for chosen_indexes in itertools.combinations(station_indexes, size):
            charge_indexes = (0, *chosen_indexes, len(route) - 1)
            valid = True
            for left, right in zip(charge_indexes, charge_indexes[1:]):
                if route_distance(scenario, route, left, right) > scenario.battery_range_km:
                    valid = False
                    break
            if valid:
                plans.append(ChargePlan(tuple(route[index] for index in chosen_indexes)))

    if not plans:
        raise ValueError(f"No feasible charging plan for route {route_id}")

    return sorted(
        plans,
        key=lambda plan: (
            len(plan.stations),
            _plan_balance_penalty(scenario, route, plan),
            plan.stations,
        ),
    )


def schedule_scenario(scenario: Scenario, max_iterations: int = 3) -> ScheduleResult:
    candidates = {
        bus.id: generate_charge_plans(scenario, bus.route_id)
        for bus in scenario.buses
    }
    plans = _initial_plans(scenario, candidates)
    result = _simulate_and_score(scenario, plans)

    iterations = 0
    for iteration in range(max_iterations):
        iterations = iteration + 1
        improved = False
        bus_order = sorted(
            scenario.buses,
            key=lambda bus: (
                -result.bus_metrics[bus.id].total_wait_minutes,
                result.bus_metrics[bus.id].arrival_minutes,
                bus.id,
            ),
        )

        for bus in bus_order:
            best_plan = plans[bus.id]
            best_result = result
            for candidate in candidates[bus.id]:
                if candidate == plans[bus.id]:
                    continue
                trial_plans = dict(plans)
                trial_plans[bus.id] = candidate
                trial_result = _simulate_and_score(scenario, trial_plans)
                if trial_result.score + 0.0001 < best_result.score:
                    best_plan = candidate
                    best_result = trial_result

            if best_plan != plans[bus.id]:
                plans[bus.id] = best_plan
                result = best_result
                improved = True

        if not improved:
            break

    final_result = _simulate_and_score(scenario, plans)
    final_result.iterations = iterations
    return final_result


def _initial_plans(
    scenario: Scenario,
    candidates: Dict[str, List[ChargePlan]],
) -> Dict[str, ChargePlan]:
    station_use = Counter()
    plans: Dict[str, ChargePlan] = {}

    for bus in sorted(scenario.buses, key=lambda item: (item.departure_minutes, item.id)):
        route = scenario.route_for_bus(bus)

        def cost(plan: ChargePlan) -> Tuple[float, int, Tuple[str, ...]]:
            congestion = sum(station_use[station] for station in plan.stations)
            balance = _plan_balance_penalty(scenario, route, plan)
            return (len(plan.stations) * 1000 + congestion * 40 + balance, len(plan.stations), plan.stations)

        chosen = min(candidates[bus.id], key=cost)
        plans[bus.id] = chosen
        station_use.update(chosen.stations)

    return plans


def _plan_balance_penalty(scenario: Scenario, route: List[str], plan: ChargePlan) -> float:
    indexes = [0]
    indexes.extend(route.index(station) for station in plan.stations)
    indexes.append(len(route) - 1)
    leg_distances = [
        route_distance(scenario, route, left, right)
        for left, right in zip(indexes, indexes[1:])
    ]
    target = scenario.battery_range_km * 0.78
    return sum(abs(distance - target) for distance in leg_distances)


def _simulate_and_score(
    scenario: Scenario,
    selected_plans: Dict[str, ChargePlan],
) -> ScheduleResult:
    result = _simulate(scenario, selected_plans)
    score, metrics = _score_result(result)
    result.score = score
    result.metrics = metrics
    return result


def _simulate(
    scenario: Scenario,
    selected_plans: Dict[str, ChargePlan],
) -> ScheduleResult:
    states: Dict[str, _BusState] = {}
    events: List[Tuple[int, int, str, str]] = []
    sequence = itertools.count()

    charger_free_at = {
        station: [0 for _ in range(config.chargers)]
        for station, config in scenario.chargers.items()
    }
    waiting_by_station: Dict[str, List[str]] = {
        station: []
        for station in scenario.chargers
    }
    queued_since: Dict[str, int] = {}
    station_schedules: Dict[str, List[dict]] = {
        station: []
        for station in scenario.chargers
    }
    operator_wait_totals = Counter()
    operator_charge_counts = Counter()
    operator_bus_counts = Counter(bus.operator for bus in scenario.buses)

    def push_event(time: int, event_type: str, bus_id: str) -> None:
        item = _Event(time, next(sequence), event_type, bus_id)
        heapq.heappush(events, item.heap_key())

    def schedule_next_leg(bus_id: str, start_time: int) -> None:
        state = states[bus_id]
        if state.index >= len(state.route) - 1:
            return

        from_stop = state.route[state.index]
        to_stop = state.route[state.index + 1]
        distance = scenario.distance_km(from_stop, to_stop)

        if state.battery_km < distance:
            raise ValueError(
                f"{bus_id} cannot travel from {from_stop} to {to_stop}: "
                f"{state.battery_km} km battery for {distance} km segment"
            )

        state.battery_km -= distance
        state.index += 1
        push_event(start_time + scenario.travel_minutes(distance), "arrive", bus_id)

    for bus in sorted(scenario.buses, key=lambda item: (item.departure_minutes, item.id)):
        route = scenario.route_for_bus(bus)
        state = _BusState(
            bus=bus,
            route=route,
            plan=selected_plans[bus.id],
            battery_km=scenario.battery_range_km,
            timeline=[
                {
                    "event": "depart",
                    "station": route[0],
                    "time": bus.departure_minutes,
                    "battery_km": scenario.battery_range_km,
                }
            ],
        )
        states[bus.id] = state
        schedule_next_leg(bus.id, bus.departure_minutes)

    def waiting_priority(bus_id: str, station: str, now: int) -> Tuple[float, int, str]:
        state = states[bus_id]
        waited = now - queued_since[bus_id]
        operator = state.bus.operator
        queued_operator_count = sum(
            1
            for queue in waiting_by_station.values()
            for queued_bus_id in queue
            if states[queued_bus_id].bus.operator == operator
        )
        operator_pressure = (
            operator_wait_totals[operator] / max(1, operator_bus_counts[operator])
            + queued_operator_count * scenario.charge_minutes
        )
        trip_age = now - state.bus.departure_minutes
        score = (
            scenario.weights.individual * waited
            + scenario.weights.operator * operator_pressure
            + scenario.weights.overall * trip_age * 0.2
        )
        return (score, -queued_since[bus_id], bus_id)

    def start_available_charges(station: str, now: int) -> None:
        free_times = charger_free_at[station]
        queue = waiting_by_station[station]

        while queue:
            free_chargers = [
                charger_index
                for charger_index, free_at in enumerate(free_times)
                if free_at <= now
            ]
            if not free_chargers:
                return

            charger_index = min(free_chargers)
            chosen_bus_id = max(queue, key=lambda item: waiting_priority(item, station, now))
            queue.remove(chosen_bus_id)

            state = states[chosen_bus_id]
            arrival_time = queued_since.pop(chosen_bus_id)
            wait_minutes = now - arrival_time
            end_time = now + scenario.charge_minutes
            free_times[charger_index] = end_time

            state.total_wait_minutes += wait_minutes
            state.max_charge_wait_minutes = max(state.max_charge_wait_minutes, wait_minutes)
            state.charge_count += 1
            operator_wait_totals[state.bus.operator] += wait_minutes
            operator_charge_counts[state.bus.operator] += 1

            booking = {
                "station": station,
                "charger": charger_index + 1,
                "bus_id": chosen_bus_id,
                "operator": state.bus.operator,
                "route_id": state.bus.route_id,
                "route_name": scenario.route_name(state.bus.route_id),
                "arrival": arrival_time,
                "wait_minutes": wait_minutes,
                "start": now,
                "end": end_time,
                "plan": state.plan.stations,
            }
            station_schedules[station].append(booking)
            state.timeline.append(
                {
                    "event": "charge",
                    "station": station,
                    "arrival": arrival_time,
                    "wait_minutes": wait_minutes,
                    "start": now,
                    "end": end_time,
                    "charger": charger_index + 1,
                    "battery_km_after": scenario.battery_range_km,
                }
            )
            push_event(end_time, "charge_complete", chosen_bus_id)

    while events:
        now = events[0][0]
        batch: List[Tuple[int, int, str, str]] = []
        while events and events[0][0] == now:
            batch.append(heapq.heappop(events))

        touched_stations = set()

        for _, _, event_type, bus_id in batch:
            state = states[bus_id]
            station = state.route[state.index]

            if event_type == "charge_complete":
                state.battery_km = scenario.battery_range_km
                state.plan_index += 1
                touched_stations.add(station)
                schedule_next_leg(bus_id, now)
                continue

            if event_type != "arrive":
                raise ValueError(f"Unknown event type: {event_type}")

            state.timeline.append(
                {
                    "event": "arrive",
                    "station": station,
                    "time": now,
                    "battery_km": state.battery_km,
                }
            )

            if state.index == len(state.route) - 1:
                state.arrival_minutes = now
                state.timeline.append(
                    {
                        "event": "trip_complete",
                        "destination": station,
                        "arrival_time": now,
                        "total_wait_minutes": state.total_wait_minutes,
                        "trip_minutes": now - state.bus.departure_minutes,
                    }
                )
                continue

            next_planned_station = (
                state.plan.stations[state.plan_index]
                if state.plan_index < len(state.plan.stations)
                else None
            )
            if station == next_planned_station:
                waiting_by_station[station].append(bus_id)
                queued_since[bus_id] = now
                touched_stations.add(station)
            else:
                schedule_next_leg(bus_id, now)

        for station in sorted(set(scenario.chargers) | touched_stations):
            start_available_charges(station, now)

    bus_metrics = {}
    for bus_id, state in states.items():
        if state.arrival_minutes is None:
            raise ValueError(f"{bus_id} never completed its route")
        bus_metrics[bus_id] = BusMetric(
            bus_id=bus_id,
            operator=state.bus.operator,
            route_id=state.bus.route_id,
            route_name=scenario.route_name(state.bus.route_id),
            departure_minutes=state.bus.departure_minutes,
            arrival_minutes=state.arrival_minutes,
            total_wait_minutes=state.total_wait_minutes,
            max_charge_wait_minutes=state.max_charge_wait_minutes,
            trip_minutes=state.arrival_minutes - state.bus.departure_minutes,
            charge_count=state.charge_count,
            plan=state.plan.stations,
        )

    for bookings in station_schedules.values():
        bookings.sort(key=lambda item: (item["start"], item["charger"], item["bus_id"]))
        for order, booking in enumerate(bookings, start=1):
            booking["order"] = order

    return ScheduleResult(
        scenario=scenario,
        selected_plans=selected_plans,
        bus_timelines={bus_id: state.timeline for bus_id, state in states.items()},
        station_schedules=station_schedules,
        bus_metrics=bus_metrics,
        metrics={},
        score=0.0,
        iterations=0,
    )


def _score_result(result: ScheduleResult) -> Tuple[float, Dict[str, float]]:
    weights = result.scenario.weights
    metrics = list(result.bus_metrics.values())
    charge_waits = [
        event["wait_minutes"]
        for timeline in result.bus_timelines.values()
        for event in timeline
        if event["event"] == "charge"
    ]
    total_wait = sum(metric.total_wait_minutes for metric in metrics)
    total_trip = sum(metric.trip_minutes for metric in metrics)
    total_charges = sum(metric.charge_count for metric in metrics)
    max_bus_wait = max((metric.total_wait_minutes for metric in metrics), default=0)
    max_charge_wait = max(charge_waits, default=0)

    operator_waits: Dict[str, List[int]] = defaultdict(list)
    operator_trips: Dict[str, List[int]] = defaultdict(list)
    route_waits: Dict[str, List[int]] = defaultdict(list)
    route_trips: Dict[str, List[int]] = defaultdict(list)
    for metric in metrics:
        operator_waits[metric.operator].append(metric.total_wait_minutes)
        operator_trips[metric.operator].append(metric.trip_minutes)
        route_waits[metric.route_id].append(metric.total_wait_minutes)
        route_trips[metric.route_id].append(metric.trip_minutes)

    operator_cost = 0.0
    for operator, waits in operator_waits.items():
        trips = operator_trips[operator]
        wait_spread = max(waits) - min(waits)
        trip_spread = max(trips) - min(trips)
        operator_cost += wait_spread * 2 + trip_spread * 0.25 + pstdev(waits)

    route_cost = 0.0
    for route_id, waits in route_waits.items():
        trips = route_trips[route_id]
        wait_spread = max(waits) - min(waits)
        trip_spread = max(trips) - min(trips)
        route_cost += wait_spread * 1.5 + trip_spread * 0.2 + pstdev(waits)

    individual_cost = (
        max_bus_wait * 4
        + max_charge_wait * 3
        + sum(wait * wait for wait in charge_waits) / max(1, result.scenario.charge_minutes)
    )
    overall_cost = total_wait + total_trip * 0.05 + total_charges * 2 + route_cost * 0.5

    score = (
        weights.individual * individual_cost
        + weights.operator * operator_cost
        + weights.overall * overall_cost
    )

    return score, {
        "score": score,
        "total_wait_minutes": float(total_wait),
        "average_wait_minutes": total_wait / max(1, len(metrics)),
        "max_bus_wait_minutes": float(max_bus_wait),
        "max_charge_wait_minutes": float(max_charge_wait),
        "average_trip_minutes": mean(metric.trip_minutes for metric in metrics),
        "total_charges": float(total_charges),
        "individual_cost": individual_cost,
        "operator_cost": operator_cost,
        "route_cost": route_cost,
        "overall_cost": overall_cost,
    }


def validate_no_charger_overlap(result: ScheduleResult) -> None:
    for station, bookings in result.station_schedules.items():
        by_charger: Dict[int, List[dict]] = defaultdict(list)
        for booking in bookings:
            by_charger[int(booking["charger"])].append(booking)
        for charger, charger_bookings in by_charger.items():
            ordered = sorted(charger_bookings, key=lambda item: item["start"])
            for previous, current in zip(ordered, ordered[1:]):
                if previous["end"] > current["start"]:
                    raise AssertionError(
                        f"Overlap at {station} charger {charger}: "
                        f"{previous['bus_id']} and {current['bus_id']}"
                    )


def validate_selected_plans(scenario: Scenario, selected_plans: Dict[str, ChargePlan]) -> None:
    buses_by_id = {bus.id: bus for bus in scenario.buses}
    for bus_id, plan in selected_plans.items():
        bus = buses_by_id[bus_id]
        route = scenario.route_for_bus(bus)
        indexes = [0]
        indexes.extend(route.index(station) for station in plan.stations)
        indexes.append(len(route) - 1)
        for left, right in zip(indexes, indexes[1:]):
            distance = route_distance(scenario, route, left, right)
            if distance > scenario.battery_range_km:
                raise AssertionError(
                    f"{bus_id} has invalid leg {route[left]} to {route[right]} "
                    f"({distance} km)"
                )
