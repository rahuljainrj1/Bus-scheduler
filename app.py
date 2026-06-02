from __future__ import annotations

import json
import re
from datetime import time
from html import escape
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from scheduler.engine import schedule_scenario
from scheduler.io import format_time, load_scenarios
from scheduler.models import Bus, ChargerStation, Route, Segment, Weights


ROOT = Path(__file__).parent
SCENARIO_DIR = ROOT / "scenarios"

METRIC_HELP = {
    "total_wait": "Total minutes all buses spent waiting for chargers. Lower means less station congestion.",
    "max_bus_wait": "Highest total charger wait experienced by any single bus. This captures the worst individual impact.",
    "average_trip": "Average minutes from each bus departure to final destination, including travel, waiting, and charging.",
    "charges": "Total number of charging sessions scheduled across all buses.",
    "score": "Weighted objective used by the scheduler. Lower is better. It combines individual wait, operator fairness, route pressure, total wait, trip time, and unnecessary charging.",
    "individual_weight": "How strongly the scheduler avoids long waits for any single bus.",
    "operator_weight": "How strongly the scheduler tries to keep each operator's fleet experience smooth and balanced.",
    "overall_weight": "How strongly the scheduler minimizes network-wide cost such as total wait, trip time, route pressure, and extra charging.",
}


@st.cache_data
def get_scenarios():
    return load_scenarios(SCENARIO_DIR.glob("*.json"))


def minutes_column(frame: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    output = frame.copy()
    for column in columns:
        if column in output.columns:
            output[column] = output[column].map(format_time)
    return output


def scenario_input_frame(scenario) -> pd.DataFrame:
    rows = []
    for bus in scenario.buses:
        rows.append(
            {
                "Bus ID": bus.id,
                "Operator": bus.operator,
                "Route": scenario.route_name(bus.route_id),
                "Route ID": bus.route_id,
                "Departure": bus.departure_minutes,
            }
        )
    return minutes_column(pd.DataFrame(rows), ["Departure"])


def route_catalog_frame(scenario) -> pd.DataFrame:
    rows = []
    for route in scenario.routes.values():
        rows.append(
            {
                "Route ID": route.id,
                "Route": route.name,
                "Stops": " -> ".join(route.stops),
            }
        )
    return pd.DataFrame(rows)


def charging_station_frame(scenario) -> pd.DataFrame:
    rows = []
    for station, config in scenario.chargers.items():
        routes_using_station = [
            route.id
            for route in scenario.routes.values()
            if station in route.stops
        ]
        rows.append(
            {
                "Station": station,
                "Chargers": config.chargers,
                "Routes": ", ".join(routes_using_station),
            }
        )
    return pd.DataFrame(rows)


def bus_summary_frame(result) -> pd.DataFrame:
    rows = []
    for metric in sorted(result.bus_metrics.values(), key=lambda item: (item.departure_minutes, item.bus_id)):
        rows.append(
            {
                "Bus ID": metric.bus_id,
                "Operator": metric.operator,
                "Route": metric.route_name,
                "Route ID": metric.route_id,
                "Departure": metric.departure_minutes,
                "Plan": " -> ".join(metric.plan),
                "Charges": metric.charge_count,
                "Total wait": metric.total_wait_minutes,
                "Max charge wait": metric.max_charge_wait_minutes,
                "Arrival": metric.arrival_minutes,
                "Trip minutes": metric.trip_minutes,
            }
        )
    return minutes_column(pd.DataFrame(rows), ["Departure", "Arrival"])


def timeline_frame(result) -> pd.DataFrame:
    rows = []
    for bus in result.scenario.buses:
        for event in result.bus_timelines[bus.id]:
            if event["event"] == "depart":
                rows.append(
                    {
                        "Bus ID": bus.id,
                        "Event": "Depart",
                        "Station": event["station"],
                        "Time": event["time"],
                        "Wait": None,
                        "Battery": event["battery_km"],
                    }
                )
            elif event["event"] == "arrive":
                rows.append(
                    {
                        "Bus ID": bus.id,
                        "Event": "Arrive",
                        "Station": event["station"],
                        "Time": event["time"],
                        "Wait": None,
                        "Battery": event["battery_km"],
                    }
                )
            elif event["event"] == "charge":
                rows.append(
                    {
                        "Bus ID": bus.id,
                        "Event": f"Charge on charger {event['charger']}",
                        "Station": event["station"],
                        "Time": event["start"],
                        "Wait": event["wait_minutes"],
                        "Battery": event["battery_km_after"],
                    }
                )
            elif event["event"] == "trip_complete":
                rows.append(
                    {
                        "Bus ID": bus.id,
                        "Event": "Trip complete",
                        "Station": event["destination"],
                        "Time": event["arrival_time"],
                        "Wait": event["total_wait_minutes"],
                        "Battery": None,
                    }
                )
    return minutes_column(pd.DataFrame(rows), ["Time"])


def station_frame(bookings: list[dict]) -> pd.DataFrame:
    rows = []
    for booking in bookings:
        rows.append(
            {
                "Order": booking["order"],
                "Charger": booking["charger"],
                "Bus ID": booking["bus_id"],
                "Operator": booking["operator"],
                "Route": booking["route_name"],
                "Route ID": booking["route_id"],
                "Arrival": booking["arrival"],
                "Wait": booking["wait_minutes"],
                "Start": booking["start"],
                "End": booking["end"],
                "Plan": " -> ".join(booking["plan"]),
            }
        )
    return minutes_column(pd.DataFrame(rows), ["Arrival", "Start", "End"])


def bus_timeline_segments(result) -> pd.DataFrame:
    rows = []
    bus_lookup = {bus.id: bus for bus in result.scenario.buses}

    for bus_id, events in result.bus_timelines.items():
        bus = bus_lookup[bus_id]
        cursor = bus.departure_minutes
        origin = result.scenario.route_for_bus(bus)[0]

        for event in events:
            if event["event"] == "depart":
                cursor = event["time"]
                origin = event["station"]
            elif event["event"] == "arrive":
                if event["time"] > cursor:
                    rows.append(
                        {
                            "Bus ID": bus_id,
                            "Operator": bus.operator,
                            "Route": result.scenario.route_name(bus.route_id),
                            "Route ID": bus.route_id,
                            "Phase": "Movement",
                            "From": origin,
                            "To": event["station"],
                            "Start": cursor,
                            "End": event["time"],
                            "Duration": event["time"] - cursor,
                            "Start time": format_time(cursor),
                            "End time": format_time(event["time"]),
                        }
                    )
                cursor = event["time"]
                origin = event["station"]
            elif event["event"] == "charge":
                if event["start"] > event["arrival"]:
                    rows.append(
                        {
                            "Bus ID": bus_id,
                            "Operator": bus.operator,
                            "Route": result.scenario.route_name(bus.route_id),
                            "Route ID": bus.route_id,
                            "Phase": "Waiting",
                            "From": event["station"],
                            "To": event["station"],
                            "Start": event["arrival"],
                            "End": event["start"],
                            "Duration": event["wait_minutes"],
                            "Start time": format_time(event["arrival"]),
                            "End time": format_time(event["start"]),
                        }
                    )
                rows.append(
                    {
                        "Bus ID": bus_id,
                        "Operator": bus.operator,
                        "Route": result.scenario.route_name(bus.route_id),
                        "Route ID": bus.route_id,
                        "Phase": "Charging",
                        "From": event["station"],
                        "To": event["station"],
                        "Start": event["start"],
                        "End": event["end"],
                        "Duration": event["end"] - event["start"],
                        "Start time": format_time(event["start"]),
                        "End time": format_time(event["end"]),
                    }
                )
                cursor = event["end"]
                origin = event["station"]

    return pd.DataFrame(rows)


def station_pressure_segments(result) -> pd.DataFrame:
    rows = []
    for station, bookings in result.station_schedules.items():
        for booking in bookings:
            if booking["start"] > booking["arrival"]:
                rows.append(
                    {
                        "Station": station,
                        "Bus ID": booking["bus_id"],
                        "Operator": booking["operator"],
                        "Route": booking["route_name"],
                        "Route ID": booking["route_id"],
                        "Phase": "Waiting",
                        "From": station,
                        "To": station,
                        "Start": booking["arrival"],
                        "End": booking["start"],
                        "Duration": booking["wait_minutes"],
                        "Start time": format_time(booking["arrival"]),
                        "End time": format_time(booking["start"]),
                    }
                )
            rows.append(
                {
                    "Station": station,
                    "Bus ID": booking["bus_id"],
                    "Operator": booking["operator"],
                    "Route": booking["route_name"],
                    "Route ID": booking["route_id"],
                    "Phase": "Charging",
                    "From": station,
                    "To": station,
                    "Start": booking["start"],
                    "End": booking["end"],
                    "Duration": booking["end"] - booking["start"],
                    "Start time": format_time(booking["start"]),
                    "End time": format_time(booking["end"]),
                }
            )
    return pd.DataFrame(rows)


def timeline_chart(frame: pd.DataFrame, y_column: str, height: int) -> alt.Chart:
    phase_scale = alt.Scale(
        domain=["Movement", "Waiting", "Charging"],
        range=["#2ca25f", "#de2d26", "#f39c12"],
    )
    return (
        alt.Chart(frame)
        .mark_bar(cornerRadius=2)
        .encode(
            x=alt.X("Start:Q", title="Time", axis=alt.Axis(labelExpr="timeFormat(datetime(2026, 0, 1, 0, datum.value), '%H:%M')")),
            x2="End:Q",
            y=alt.Y(f"{y_column}:N", title=None, sort=alt.SortField("Start", order="ascending")),
            color=alt.Color("Phase:N", scale=phase_scale, legend=alt.Legend(orient="top")),
            tooltip=[
                y_column,
                "Bus ID:N",
                "Operator:N",
                "Route:N",
                "Route ID:N",
                "Phase:N",
                "From:N",
                "To:N",
                "Start time:N",
                "End time:N",
                "Duration:Q",
            ],
        )
        .properties(height=height)
        .interactive()
    )


def render_metric_card(container, label: str, value: str, help_text: str) -> None:
    container.markdown(
        f"""
        <div class="metric-card">
          <div class="metric-label">
            {escape(label)}
            <span class="info-wrapper" tabindex="0" aria-label="{escape(help_text)}">
              <span class="info-marker">i</span>
              <span class="info-tooltip">{escape(help_text)}</span>
            </span>
          </div>
          <div class="metric-value">{escape(value)}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_control_label(label: str, help_text: str) -> None:
    st.markdown(
        f"""
        <div class="control-label">
          {escape(label)}
          <span class="info-wrapper" tabindex="0" aria-label="{escape(help_text)}">
            <span class="info-marker">i</span>
            <span class="info-tooltip">{escape(help_text)}</span>
          </span>
        </div>
        """,
        unsafe_allow_html=True,
    )


def edit_state_key(scenario_id: str) -> str:
    return f"scenario_edits::{scenario_id}"


def get_edit_state(scenario_id: str) -> dict:
    key = edit_state_key(scenario_id)
    if key not in st.session_state:
        st.session_state[key] = {
            "routes": {},
            "segments": [],
            "chargers": {},
            "buses": [],
        }
    return st.session_state[key]


def segment_distance(scenario, from_stop: str, to_stop: str) -> int | None:
    try:
        return scenario.distance_km(from_stop, to_stop)
    except KeyError:
        return None


def parse_stops(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


def parse_distances(value: str) -> list[int]:
    if not value.strip():
        return []
    distances = []
    for part in value.split(","):
        distance = int(part.strip())
        if distance <= 0:
            raise ValueError("Distances must be positive integers.")
        distances.append(distance)
    return distances


def scenario_to_payload(scenario) -> dict:
    return {
        "id": scenario.id,
        "name": scenario.name,
        "description": scenario.description,
        "network": {
            "speed_kmph": scenario.speed_kmph,
            "segments": [
                {
                    "from": segment.from_stop,
                    "to": segment.to_stop,
                    "distance_km": segment.distance_km,
                }
                for segment in scenario.segments
            ],
        },
        "routes": {
            route_id: {
                "name": route.name,
                "stops": route.stops,
            }
            for route_id, route in scenario.routes.items()
        },
        "charging": {
            "battery_range_km": scenario.battery_range_km,
            "charge_minutes": scenario.charge_minutes,
            "stations": {
                station: {"chargers": config.chargers}
                for station, config in scenario.chargers.items()
            },
        },
        "weights": {
            "individual": scenario.weights.individual,
            "operator": scenario.weights.operator,
            "overall": scenario.weights.overall,
        },
        "buses": [
            {
                "id": bus.id,
                "operator": bus.operator,
                "route_id": bus.route_id,
                "departure": format_time(bus.departure_minutes).split(" ")[0],
            }
            for bus in scenario.buses
        ],
    }


def scenario_json(scenario) -> str:
    return json.dumps(scenario_to_payload(scenario), indent=2)


def scenario_json_for_save(scenario, scenario_id: str, scenario_name: str) -> str:
    payload = scenario_to_payload(scenario)
    payload["id"] = scenario_id
    payload["name"] = scenario_name
    return json.dumps(payload, indent=2)


def slugify(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", value.strip().lower()).strip("_")
    return slug or "edited_scenario"


def merge_scenario_edits(scenario):
    state = get_edit_state(scenario.id)
    routes = {**scenario.routes, **state["routes"]}
    chargers = {**scenario.chargers, **state["chargers"]}
    segments = list(scenario.segments)

    for extra_segment in state["segments"]:
        exists = any(
            {
                segment.from_stop,
                segment.to_stop,
            }
            == {
                extra_segment.from_stop,
                extra_segment.to_stop,
            }
            for segment in segments
        )
        if not exists:
            segments.append(extra_segment)

    buses = [*scenario.buses, *state["buses"]]
    return (
        scenario.with_routes(routes)
        .with_segments(segments)
        .with_chargers(chargers)
        .with_buses(buses)
    )


def render_scenario_editor(scenario):
    state = get_edit_state(scenario.id)
    edited = merge_scenario_edits(scenario)

    with st.expander("Scenario editor", expanded=False):
        st.caption("Temporary edits for this run. Add routes, buses, and charger capacity, then the scheduler recomputes immediately.")
        st.dataframe(route_catalog_frame(edited), width="stretch", hide_index=True)
        st.dataframe(charging_station_frame(edited), width="stretch", hide_index=True)

        route_form, bus_form, station_form = st.columns(3)

        with route_form:
            with st.form(f"add_route::{scenario.id}", clear_on_submit=True):
                st.subheader("Add route")
                route_id = st.text_input("Route ID", placeholder="blr_mysuru")
                route_name = st.text_input("Route name", placeholder="Bengaluru -> Mysuru")
                stops_text = st.text_input("Stops", placeholder="Bengaluru, A, B, Mysuru")
                distances_text = st.text_input(
                    "Leg distances",
                    placeholder="100, 120, 140",
                    help="Optional if all adjacent legs already exist. Otherwise provide one distance per leg.",
                )
                charging_text = st.text_input(
                    "Charging stops",
                    placeholder="A, B",
                    help="Optional. New charging stops are added to the shared charger pool.",
                )
                charger_count = st.number_input("Chargers for new charging stops", min_value=1, value=1, step=1)
                submitted_route = st.form_submit_button("Add route")

            if submitted_route:
                route_id = route_id.strip()
                route_name = route_name.strip() or route_id
                stops = parse_stops(stops_text)
                charging_stops = parse_stops(charging_text)

                errors = []
                try:
                    distances = parse_distances(distances_text)
                except ValueError as error:
                    distances = []
                    errors.append(str(error))

                if not route_id:
                    errors.append("Route ID is required.")
                if route_id in edited.routes:
                    errors.append(f"Route ID `{route_id}` already exists.")
                if len(stops) < 2:
                    errors.append("A route needs at least two stops.")
                if distances and len(distances) != len(stops) - 1:
                    errors.append("Leg distances must have exactly one value per adjacent stop pair.")
                for charging_stop in charging_stops:
                    if charging_stop not in stops:
                        errors.append(f"Charging stop `{charging_stop}` is not in the route stops.")

                new_segments = []
                if not errors:
                    for index, (from_stop, to_stop) in enumerate(zip(stops, stops[1:])):
                        existing_distance = segment_distance(edited, from_stop, to_stop)
                        provided_distance = distances[index] if distances else None

                        if existing_distance is None and provided_distance is None:
                            errors.append(
                                f"Missing distance for `{from_stop}` to `{to_stop}`. "
                                "Provide leg distances or use existing network legs."
                            )
                        elif existing_distance is not None and provided_distance is not None and existing_distance != provided_distance:
                            errors.append(
                                f"`{from_stop}` to `{to_stop}` already exists as {existing_distance} km."
                            )
                        elif existing_distance is None and provided_distance is not None:
                            new_segments.append(
                                Segment(
                                    from_stop=from_stop,
                                    to_stop=to_stop,
                                    distance_km=provided_distance,
                                )
                            )

                if errors:
                    for error in errors:
                        st.error(error)
                else:
                    state["routes"][route_id] = Route(id=route_id, name=route_name, stops=stops)
                    state["segments"].extend(new_segments)
                    for charging_stop in charging_stops:
                        if charging_stop not in edited.chargers:
                            state["chargers"][charging_stop] = ChargerStation(
                                station=charging_stop,
                                chargers=int(charger_count),
                            )
                    st.success(f"Added route `{route_id}`.")
                    st.rerun()

        with bus_form:
            with st.form(f"add_bus::{scenario.id}", clear_on_submit=True):
                st.subheader("Add bus")
                bus_id = st.text_input("Bus ID", placeholder=f"bus-extra-{len(edited.buses) + 1:02}")
                operator = st.text_input("Operator", placeholder="kpn")
                route_id = st.selectbox(
                    "Route",
                    list(edited.routes.keys()),
                    format_func=lambda value: f"{edited.route_name(value)} ({value})",
                )
                departure = st.time_input("Departure", value=time(19, 0), step=60)
                submitted_bus = st.form_submit_button("Add bus")

            if submitted_bus:
                bus_id = bus_id.strip()
                operator = operator.strip().lower()
                existing_bus_ids = {bus.id for bus in edited.buses}
                errors = []
                if not bus_id:
                    errors.append("Bus ID is required.")
                if bus_id in existing_bus_ids:
                    errors.append(f"Bus ID `{bus_id}` already exists.")
                if not operator:
                    errors.append("Operator is required.")

                if errors:
                    for error in errors:
                        st.error(error)
                else:
                    state["buses"].append(
                        Bus(
                            id=bus_id,
                            operator=operator,
                            route_id=route_id,
                            departure_minutes=departure.hour * 60 + departure.minute,
                        )
                    )
                    st.success(f"Added bus `{bus_id}`.")
                    st.rerun()

        with station_form:
            with st.form(f"edit_station::{scenario.id}", clear_on_submit=True):
                st.subheader("Edit charging")
                station = st.text_input("Station", placeholder="B")
                charger_slots = st.number_input("Charger slots", min_value=1, value=1, step=1)
                submitted_station = st.form_submit_button("Add / update station")

            if submitted_station:
                station = station.strip()
                all_route_stops = {
                    stop
                    for route in edited.routes.values()
                    for stop in route.stops
                }
                errors = []
                if not station:
                    errors.append("Station is required.")
                if station not in all_route_stops:
                    errors.append("Station must appear in at least one route before it can be scheduled.")

                if errors:
                    for error in errors:
                        st.error(error)
                else:
                    state["chargers"][station] = ChargerStation(
                        station=station,
                        chargers=int(charger_slots),
                    )
                    st.success(f"Set `{station}` to {int(charger_slots)} charger slot(s).")
                    st.rerun()

        edited = merge_scenario_edits(scenario)
        edited_payload = scenario_json(edited)
        save_name = st.text_input(
            "Edited scenario filename",
            value=f"{slugify(edited.id)}_edited.json",
            help="Saved under the scenarios folder when you click Save.",
        )
        save_col, download_col, clear_col = st.columns(3)
        with save_col:
            if st.button("Save edited scenario file", key=f"save_edits::{scenario.id}"):
                filename = slugify(Path(save_name).stem) + ".json"
                target = SCENARIO_DIR / filename
                saved_id = Path(filename).stem
                saved_name = f"{edited.name} (edited)"
                target.write_text(scenario_json_for_save(edited, saved_id, saved_name))
                get_scenarios.clear()
                st.success(f"Saved `{target.name}`.")
                st.rerun()
        with download_col:
            st.download_button(
                "Download edited JSON",
                edited_payload,
                file_name=save_name if save_name.endswith(".json") else f"{save_name}.json",
                mime="application/json",
                key=f"download_edits::{scenario.id}",
            )
        with clear_col:
            clear_clicked = st.button("Clear temporary edits", key=f"clear_edits::{scenario.id}")

        if clear_clicked:
            st.session_state[edit_state_key(scenario.id)] = {
                "routes": {},
                "segments": [],
                "chargers": {},
                "buses": [],
            }
            st.rerun()

    return edited


st.set_page_config(page_title="Bus Charging Scheduler", layout="wide")
st.title("Bus Charging Scheduler")
st.markdown(
    """
    <style>
      .metric-card {
        border: 1px solid rgba(49, 51, 63, 0.18);
        border-radius: 8px;
        padding: 12px 14px;
        min-height: 86px;
        background: rgba(255, 255, 255, 0.02);
      }
      .metric-label,
      .control-label {
        color: rgba(49, 51, 63, 0.78);
        font-size: 0.92rem;
        font-weight: 600;
        line-height: 1.25;
        margin-bottom: 4px;
      }
      .metric-value {
        color: rgb(49, 51, 63);
        font-size: 1.75rem;
        font-weight: 700;
        line-height: 1.2;
      }
      .info-wrapper {
        position: relative;
        display: inline-flex;
        align-items: center;
        vertical-align: 1px;
      }
      .info-marker {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        width: 15px;
        height: 15px;
        margin-left: 5px;
        border: 1px solid rgba(49, 51, 63, 0.55);
        border-radius: 50%;
        color: rgba(49, 51, 63, 0.75);
        font-size: 10px;
        font-weight: 700;
        cursor: default;
      }
      .info-tooltip {
        position: absolute;
        left: 50%;
        top: calc(100% + 8px);
        z-index: 9999;
        width: max-content;
        max-width: 280px;
        padding: 8px 10px;
        border-radius: 6px;
        background: rgb(31, 41, 55);
        color: white;
        box-shadow: 0 10px 24px rgba(0, 0, 0, 0.18);
        font-size: 12px;
        font-weight: 500;
        line-height: 1.35;
        opacity: 0;
        pointer-events: none;
        transform: translateX(-50%) translateY(-2px);
        transition: opacity 120ms ease, transform 120ms ease;
        visibility: hidden;
        white-space: normal;
      }
      .info-tooltip::before {
        content: "";
        position: absolute;
        left: 50%;
        top: -5px;
        width: 10px;
        height: 10px;
        background: rgb(31, 41, 55);
        transform: translateX(-50%) rotate(45deg);
      }
      .info-wrapper:hover .info-tooltip,
      .info-wrapper:focus .info-tooltip,
      .info-wrapper:focus-within .info-tooltip,
      .info-marker:hover + .info-tooltip {
        opacity: 1;
        transform: translateX(-50%) translateY(0);
        visibility: visible;
      }
    </style>
    """,
    unsafe_allow_html=True,
)

scenarios = get_scenarios()
scenario_by_name = {scenario.name: scenario for scenario in scenarios}
selected_name = st.selectbox("Scenario", list(scenario_by_name.keys()))
base_scenario = scenario_by_name[selected_name]

with st.expander("Weights", expanded=False):
    left, middle, right = st.columns(3)
    with left:
        render_control_label("Individual", METRIC_HELP["individual_weight"])
        individual = st.number_input(
            "Individual weight",
            min_value=0.0,
            value=float(base_scenario.weights.individual),
            step=0.25,
            label_visibility="collapsed",
        )
    with middle:
        render_control_label("Operator", METRIC_HELP["operator_weight"])
        operator = st.number_input(
            "Operator weight",
            min_value=0.0,
            value=float(base_scenario.weights.operator),
            step=0.25,
            label_visibility="collapsed",
        )
    with right:
        render_control_label("Overall", METRIC_HELP["overall_weight"])
        overall = st.number_input(
            "Overall weight",
            min_value=0.0,
            value=float(base_scenario.weights.overall),
            step=0.25,
            label_visibility="collapsed",
        )

scenario = base_scenario.with_weights(
    Weights(individual=individual, operator=operator, overall=overall)
)
scenario = render_scenario_editor(scenario)

try:
    with st.spinner("Scheduling buses"):
        result = schedule_scenario(scenario)
except ValueError as error:
    st.error(str(error))
    st.stop()

metric_cols = st.columns(5)
render_metric_card(
    metric_cols[0],
    "Total wait",
    f"{result.metrics['total_wait_minutes']:.0f} min",
    METRIC_HELP["total_wait"],
)
render_metric_card(
    metric_cols[1],
    "Max bus wait",
    f"{result.metrics['max_bus_wait_minutes']:.0f} min",
    METRIC_HELP["max_bus_wait"],
)
render_metric_card(
    metric_cols[2],
    "Avg trip",
    f"{result.metrics['average_trip_minutes']:.0f} min",
    METRIC_HELP["average_trip"],
)
render_metric_card(
    metric_cols[3],
    "Charges",
    f"{result.metrics['total_charges']:.0f}",
    METRIC_HELP["charges"],
)
render_metric_card(
    metric_cols[4],
    "Score",
    f"{result.score:.1f}",
    METRIC_HELP["score"],
)

input_tab, timeline_tab, bus_tab, station_tab, raw_tab = st.tabs(
    ["Scenario Input", "Timeline", "Bus Timetable", "Station Order", "Raw Data"]
)

with input_tab:
    st.subheader(scenario.description)
    st.dataframe(route_catalog_frame(scenario), width="stretch", hide_index=True)
    st.dataframe(scenario_input_frame(scenario), width="stretch", hide_index=True)

with timeline_tab:
    bus_segments = bus_timeline_segments(result)
    station_segments = station_pressure_segments(result)
    st.altair_chart(
        timeline_chart(bus_segments, "Bus ID", max(420, len(result.scenario.buses) * 28)),
        width="stretch",
    )
    st.altair_chart(
        timeline_chart(station_segments, "Station", 260),
        width="stretch",
    )

with bus_tab:
    st.dataframe(bus_summary_frame(result), width="stretch", hide_index=True)
    st.dataframe(timeline_frame(result), width="stretch", hide_index=True)

with station_tab:
    station_tabs = st.tabs(scenario.charging_station_names())
    for tab, station in zip(station_tabs, scenario.charging_station_names()):
        with tab:
            st.dataframe(station_frame(result.station_schedules[station]), width="stretch", hide_index=True)

with raw_tab:
    st.json(
        {
            "scenario": scenario.id,
            "weights": {
                "individual": scenario.weights.individual,
                "operator": scenario.weights.operator,
                "overall": scenario.weights.overall,
            },
            "selected_plans": {
                bus_id: plan.stations
                for bus_id, plan in result.selected_plans.items()
            },
            "routes": {
                route_id: route.stops
                for route_id, route in scenario.routes.items()
            },
            "metrics": result.metrics,
        }
    )
