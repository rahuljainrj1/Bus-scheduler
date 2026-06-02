# Architecture

## Scheduler approach

The scheduler uses a data-driven heuristic framework:

1. Load a scenario from JSON into typed models.
2. Generate every feasible charging plan for each bus route.
3. Pick an initial plan mix that avoids overloading the same stations.
4. Simulate all buses concurrently through shared station chargers.
5. Use weighted queue priority when multiple buses wait at the same charger.
6. Run local search over bus charge-plan choices and keep changes that improve the weighted objective.

This is not a mathematical proof of optimality. It is intentionally small, inspectable, and easy to extend. For this assignment, that is a better fit than burying the problem inside a solver model that is harder to explain and harder to change live.

## Data structure

Each scenario file describes the world:

- `network.segments`: distance between connected stops
- `network.speed_kmph`: travel speed
- `routes`: named ordered stop lists
- `charging.battery_range_km`: bus range from full charge
- `charging.charge_minutes`: fixed charge duration
- `charging.stations`: charger count per scheduling station
- `weights`: individual, operator, and overall objective weights
- `buses`: id, operator, route ID, and departure time

The loader remains backward compatible with the assignment's original single-route format. When it sees `route.stops` and bus `direction` values, it maps them into named routes `BK` and `KB`.

The code does not assume exactly four charging stations, one route, bidirectional-only routes, or exactly one charger per station. The current data has A, B, C, and D with one charger because that is what the assessment specifies.

## Output structure

`schedule_scenario()` returns a `ScheduleResult` containing:

- `selected_plans`: charging stations chosen for each bus
- `bus_timelines`: depart, arrive, charge, and complete events per bus
- `station_schedules`: charger order per station
- `bus_metrics`: wait time, trip time, charge count, final arrival per bus
- `metrics`: network-level costs and summary values

The Streamlit UI is only a presentation layer over this result.

## UI scenario editing

The app has a scenario editor for live what-if testing. It can add routes, add buses, add charging stations, and change station charger slots. These edits are held in Streamlit session state and merged into the selected scenario before scheduling.

The editor can also save the edited scenario as a new JSON file under `scenarios/` or download the JSON from the browser. Saved files use the multi-route schema, even if the original loaded file used the legacy bidirectional format.

## Weighted rules

The current objective has three parts:

- Individual cost: penalizes large per-bus and per-charge waits, especially outliers.
- Operator cost: penalizes uneven wait and trip spread within each operator fleet.
- Overall cost: penalizes total wait, trip time, and unnecessary charging.
- Route cost: penalizes uneven wait and trip spread within each route, folded into overall network cost.

Weights are read from scenario data and can be changed in one obvious place. The UI also exposes temporary overrides.

## Future changes anticipated

### Add a station

Add the station to one or more route stop lists, add adjacent network segments, and add it under `charging.stations` if it has schedulable chargers. Candidate plan generation automatically includes it.

### Change a segment distance

Edit the matching segment in JSON. Feasible plan generation and travel times are recomputed from data.

### Add multiple chargers at a station

Change the station's `chargers` value from `1` to a larger number. The simulation already tracks independent charger timelines.

### Add a new operator

Use the new operator name in bus records. Operator-level scoring groups dynamically by string value.

### Add more buses

Add bus objects to the scenario file. Runtime grows with bus count and candidate plans, but no schema or engine rewrite is needed.

### Add a new route

Add another entry under `routes` and assign buses to its `route_id`. If it shares stations with existing routes, those buses contend for the same station chargers automatically.

### Add a new scenario

Drop a new JSON file into `scenarios/`. The app discovers scenario files on startup.

### Change route labels

Routes are already named by `route_id`, so labels can change in data without touching the scheduler.

### Add priority buses

Add a field such as `"priority": 2` to bus data, parse it into the `Bus` model, and include it in `waiting_priority` or `_score_result`.

### Add time-of-day electricity costs

Add a station cost calendar to scenario data. Score each charge booking by start/end time in `_score_result`. The event simulation already records exact charge windows.

### Add driver shifts

Add shift deadline fields to bus data. Penalize late arrivals or long layovers in `_score_result`.

### Add station maintenance windows

Add unavailable intervals to station data. The charger availability logic would skip those intervals when assigning start times. The rest of the model stays stable.

### Add multiple routes sharing stations

Represent each bus with a `route_id` and load multiple route definitions. Station schedules are keyed by station name, so shared stations contend globally.

## Assumptions

- All buses start full at Bengaluru or Kochi.
- Charging always fills to full and always takes the scenario's fixed charge duration.
- Buses can wait at stations without blocking road movement.
- Endpoint charging is outside the scheduling problem.
- Travel speed is constant and deterministic.
- The scheduler may use more than two charges if that improves the weighted schedule, but the scoring discourages unnecessary charges.

## Adding a new rule

Most new soft rules should be implemented as another cost term in `_score_result`:

```python
driver_shift_cost = sum(
    max(0, metric.arrival_minutes - shift_deadline[metric.bus_id])
    for metric in metrics
)

score = (
    weights.individual * individual_cost
    + weights.operator * operator_cost
    + weights.overall * overall_cost
    + weights.driver_shift * driver_shift_cost
)
```

Rules that affect who charges first belong in `waiting_priority`. Hard rules belong in plan generation or validation.
