from pathlib import Path

from scheduler.engine import (
    generate_charge_plans,
    schedule_scenario,
    validate_no_charger_overlap,
    validate_selected_plans,
)
from scheduler.io import load_scenarios
from scheduler.models import Bus, Route, Segment


ROOT = Path(__file__).resolve().parents[1]


def test_all_scenarios_are_schedulable():
    scenarios = load_scenarios((ROOT / "scenarios").glob("*.json"))
    assert len(scenarios) == 5

    for scenario in scenarios:
        result = schedule_scenario(scenario, max_iterations=2)
        validate_selected_plans(scenario, result.selected_plans)
        validate_no_charger_overlap(result)
        assert len(result.bus_metrics) == len(scenario.buses)
        assert result.metrics["total_charges"] >= len(scenario.buses) * 2


def test_plan_generation_keeps_each_leg_within_range():
    scenario = load_scenarios((ROOT / "scenarios").glob("*.json"))[0]

    for route_id in ("BK", "KB"):
        plans = generate_charge_plans(scenario, route_id)
        assert plans
        assert min(len(plan.stations) for plan in plans) == 2


def test_can_schedule_multiple_named_routes_sharing_stations():
    scenario = load_scenarios((ROOT / "scenarios").glob("*.json"))[0]
    scenario = scenario.with_routes(
        {
            **scenario.routes,
            "blr_mysuru": Route(
                id="blr_mysuru",
                name="Bengaluru -> Mysuru",
                stops=["Bengaluru", "A", "B", "Mysuru"],
            ),
        }
    ).with_segments(
        [
            *scenario.segments,
            Segment(from_stop="B", to_stop="Mysuru", distance_km=140),
        ]
    ).with_buses(
        [
            *scenario.buses,
            Bus(
                id="bus-extra-01",
                operator="kpn",
                route_id="blr_mysuru",
                departure_minutes=19 * 60,
            ),
        ]
    )

    result = schedule_scenario(scenario, max_iterations=2)

    validate_selected_plans(scenario, result.selected_plans)
    validate_no_charger_overlap(result)
    assert result.bus_metrics["bus-extra-01"].route_id == "blr_mysuru"
