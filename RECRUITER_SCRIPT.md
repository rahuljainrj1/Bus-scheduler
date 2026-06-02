# Recruiter Walkthrough Script

Hi, my name is Rahul. I will walk you through my bus charging scheduler solution: the problem I solved, why I chose this approach, how the algorithm works, what the app shows, and the current results.

## Problem Summary

The assignment is about scheduling electric buses on fixed routes with shared charging stations.

Each bus starts fully charged, can travel 240 km on one charge, and every charge takes exactly 25 minutes. The difficult part is choosing where each bus should charge and deciding the order in which buses use shared chargers when multiple buses reach the same station around the same time.

The scheduler must satisfy hard rules:

- no bus should run out of battery
- one bus per charger slot at a time
- buses must follow route order
- charging time is fixed

It also optimizes soft goals:

- avoid one bus waiting too long
- keep each operator's fleet running smoothly
- reduce total network time and congestion

## Architecture Choice

I made the solution data-driven.

Instead of hardcoding only Bengaluru to Kochi, I modelled the world as network segments, named routes, charging stations, charger slot counts, buses assigned to routes, and tunable weights.

This means the app can handle more than a bidirectional route. A bus has a `route_id`, and multiple routes can share the same charging station. If two routes both use station B, they compete for the same charger pool.

I also added a scenario editor in the UI. From the app, a reviewer can add a route, add a bus, add a charging station, or change charger slots. The edited scenario can also be saved or downloaded as JSON.

## Optimization Approach

The optimization uses a heuristic local search.

I chose this because the assignment values an explainable and extensible scheduling framework. A full mathematical optimizer like MILP or CP-SAT could work, but it would be harder to explain and harder to extend live during an interview. My approach is practical, transparent, and easy to change when new rules are added.

The algorithm has five main steps.

First, for every route, it generates all valid charging plans. A plan is valid only if the bus never travels more than 240 km between charges.

Second, it picks an initial plan for every bus. This is a greedy starting point. It prefers fewer charging stops, avoids sending too many buses to the same station, and tries to keep battery usage balanced.

Third, it simulates the whole network. Buses move, consume battery, arrive at stations, wait if a charger is busy, charge for 25 minutes, and then continue.

Fourth, it scores the schedule. The score combines individual wait, operator fairness, route pressure, total wait, trip time, and number of charges. Lower score is better.

Fifth, it tries local improvements. For one bus at a time, it tries another valid charging plan, simulates the full network again, and keeps the change only if the score improves.

In simple terms: make a good first schedule, try small changes, keep changes that improve the score, and stop when nothing gets better.

## Calculation Example

Suppose a bus goes from Bengaluru to A.

The distance is 100 km. Since speed is 60 km per hour, I treat that as 100 minutes of travel.

The bus starts with 240 km range. After Bengaluru to A:

```text
240 - 100 = 140 km battery remaining
```

If the bus charges at A, charging takes 25 minutes and the battery goes back to 240 km.

If the bus reaches a charger at 22:00 but the charger is free only at 22:15:

```text
wait time = 15 minutes
charge starts = 22:15
charge ends = 22:40
```

That same logic is applied event by event for every bus.

## UI and Visualization

The Streamlit app has:

- scenario dropdown
- scenario input view
- route and bus tables
- per-bus timetable
- per-station charging order
- raw JSON output
- timeline visualization

The timeline makes congestion visible:

```text
Green = movement
Red = waiting
Orange = charging
```

If a station has many red bars, that station is the bottleneck.

## Results

For the bundled scenarios:

- Scenario 1, even spacing: total wait 65 minutes, max bus wait 10 minutes, average trip 593 minutes, 40 charges.
- Scenario 2, bunched start: total wait 341 minutes, max bus wait 40 minutes, average trip 607 minutes, 40 charges.
- Scenario 3, asymmetric load: total wait 25 minutes, max bus wait 10 minutes, average trip 592 minutes, 28 charges.
- Scenario 4, operator-heavy: total wait 65 minutes, max bus wait 10 minutes, average trip 593 minutes, 40 charges.
- Scenario 5, worst case convergence: total wait 360 minutes, max bus wait 52 minutes, average trip 608 minutes, 40 charges.

These results make intuitive sense. The even and asymmetric cases have low waiting. The bunched and worst-case scenarios create more contention, so total wait and max wait increase.

## Complexity

Let:

- `B` be number of buses
- `K` be number of charging stations on a route
- `P` be number of feasible charging plans per bus
- `L` be number of stops on a route
- `I` be number of local-search iterations

In the worst case, `P` can be up to `2^K`, because every station can be selected or skipped.

One simulation is roughly:

```text
O(B * L + B^2)
```

The local search tries candidate plans for each bus, so the worst-case time complexity is:

```text
O(I * B * P * simulation_cost)
```

Space complexity is mainly storing candidate plans and timelines:

```text
O(B * P * K + B * L)
```

For this assignment, with around 20 buses and 4 charging stations, this is manageable.

## Tradeoffs

This is not an exact mathematical optimizer. It does not guarantee the absolute global optimum.

But it is explainable, fast for the given scenarios, easy to extend, data-driven, and suitable for live changes like adding routes, buses, stations, or charger slots.

That tradeoff felt right because the prompt emphasizes scalable design and the ability to add new rules without rewriting the engine.

## Closing

Overall, my goal was to build a scheduler that is correct, understandable, and flexible.

It respects all hard constraints, gives tunable control over the optimization goals, supports multiple routes sharing chargers, and provides a UI that makes the result easy to inspect visually.
