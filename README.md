# Bus Charging Scheduler

Streamlit app for the Exponent Energy take-home assignment. It reads scenario JSON files, creates feasible charging plans for each bus, schedules shared station chargers, and shows per-bus and per-station outputs.

## Run locally

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

The app opens with a scenario dropdown. Pick any of the five bundled scenarios to see the input table, timeline visualization, bus timetables, station charging order, selected charge plans, and schedule metrics.

Use the `Scenario editor` expander to temporarily add or edit:

- a route, including new leg distances if the route uses network legs that do not already exist
- charging stops for that route
- a bus assigned to any route
- a charging station
- charger slots at an existing station

These edits are in-memory until saved. Use `Save edited scenario file` to write a new scenario JSON under `scenarios/`, or `Download edited JSON` to export it from the UI.

## Test

```bash
source .venv/bin/activate
pip install pytest
python -m pytest -q
```

## Change a weight

Weights live in each scenario file under `weights`.

```json
"weights": {
  "individual": 1.0,
  "operator": 2.0,
  "overall": 1.0
}
```

You can also tune them in the Streamlit app through the `Weights` expander. The scheduler receives the final values as a `Weights` object:

```python
scenario = scenario.with_weights(
    Weights(individual=1.0, operator=2.0, overall=1.0)
)
result = schedule_scenario(scenario)
```

## Add a scenario

Create another JSON file in `scenarios/` with:

- named routes
- network segment distances
- speed
- battery range and charge duration
- station charger counts
- weights
- bus list

No code change is needed if the file follows the same schema.

The loader also supports the original single-route assignment format and maps `BK` / `KB` into named route IDs automatically.

Example multi-route shape:

```json
{
  "network": {
    "speed_kmph": 60,
    "segments": [
      {"from": "Bengaluru", "to": "A", "distance_km": 100},
      {"from": "A", "to": "B", "distance_km": 120},
      {"from": "B", "to": "Mysuru", "distance_km": 140}
    ]
  },
  "routes": {
    "blr_kochi": {"name": "Bengaluru -> Kochi", "stops": ["Bengaluru", "A", "B", "C", "D", "Kochi"]},
    "blr_mysuru": {"name": "Bengaluru -> Mysuru", "stops": ["Bengaluru", "A", "B", "Mysuru"]}
  },
  "buses": [
    {"id": "bus-001", "operator": "kpn", "route_id": "blr_mysuru", "departure": "19:00"}
  ]
}
```

## Add a soft rule

Soft rules are centralized in `scheduler/engine.py`:

- queue priority: `_simulate(...).waiting_priority`
- final schedule scoring: `_score_result`

For example, to add a driver-shift pressure rule, add a new scenario weight, compute that pressure in `_score_result`, and include it in the weighted score. The simulation and UI do not need to be rewritten.

## Current approach

The engine generates all feasible charge plans per route, chooses an initial balanced set, simulates chargers as shared resources, then runs local search over each bus's candidate plans to reduce the weighted objective. It is a pragmatic heuristic rather than an exact optimizer, chosen because the assignment values explainability, extensibility, and quick iteration.
