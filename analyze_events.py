"""MQTT JSONL-eseménynapló összesítése futásonként."""

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path
from statistics import mean
from typing import Any, Dict, List, Tuple


PROJECT_DIR = Path(__file__).resolve().parent
CONFIG_PATH = PROJECT_DIR / "config.json"
STATE_NAMES = ("STARVED", "WORKING", "BLOCKED")


def load_config() -> Dict[str, Any]:
    with CONFIG_PATH.open("r", encoding="utf-8") as config_file:
        return json.load(config_file)


def event_order(event: Dict[str, Any], fallback_index: int) -> Tuple[float, int, int]:
    """Szimulációs idő, eseménysorszám, majd fájlsorrend szerint rendez."""
    event_id = str(event.get("event_id", ""))
    try:
        sequence = int(event_id.rsplit("-", 1)[1])
    except (IndexError, ValueError):
        sequence = fallback_index
    return (
        float(event["simulation_time_min"]),
        sequence,
        fallback_index,
    )


def read_runs(path: Path) -> Tuple[Dict[str, List[Dict[str, Any]]], Dict[str, int]]:
    """Beolvassa a naplót, és eseményazonosító alapján kiszűri az ismétléseket."""
    runs: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    duplicate_counts: Dict[str, int] = defaultdict(int)
    seen_event_ids = set()

    if not path.exists():
        raise FileNotFoundError(
            "Nem találom az eseménynaplót: {}. Előbb futtasd a feliratkozót "
            "és a szimulátort.".format(path)
        )

    with path.open("r", encoding="utf-8") as event_file:
        for line_number, raw_line in enumerate(event_file, start=1):
            if not raw_line.strip():
                continue
            try:
                event = json.loads(raw_line)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    "Hibás JSON a napló {}. sorában.".format(line_number)
                ) from exc

            if not isinstance(event, dict):
                raise ValueError(
                    "A napló {}. sora nem JSON-objektum.".format(line_number)
                )
            if event.get("origin") == "verification":
                continue

            required = ("run_id", "event_id", "simulation_time_min", "event_type")
            missing = [field for field in required if field not in event]
            if missing:
                raise ValueError(
                    "Hiányzó mező(k) a napló {}. sorában: {}".format(
                        line_number, ", ".join(missing)
                    )
                )

            run_id = str(event["run_id"])
            event_id = str(event["event_id"])
            deduplication_key = (run_id, event_id)
            if deduplication_key in seen_event_ids:
                duplicate_counts[run_id] += 1
                continue

            seen_event_ids.add(deduplication_key)
            runs[run_id].append(event)

    for run_id, events in runs.items():
        indexed_events = list(enumerate(events))
        indexed_events.sort(key=lambda pair: event_order(pair[1], pair[0]))
        runs[run_id] = [event for _, event in indexed_events]

    complete_runs = {}
    incomplete_runs = []
    for run_id, events in runs.items():
        event_types = {event["event_type"] for event in events}
        if "run_started" not in event_types:
            # A régi sémájú bejegyzéseket átugorjuk, de az új séma minden
            # futásához kötelező a run_started esemény.
            if any("schema_version" in event for event in events):
                incomplete_runs.append("{} (hiányzik a run_started esemény)".format(run_id))
            continue
        if "run_finished" not in event_types:
            incomplete_runs.append("{} (hiányzik a run_finished esemény)".format(run_id))
            continue
        complete_runs[run_id] = events

    if incomplete_runs:
        raise ValueError(
            "Az eseménynapló hiányos futás(oka)t tartalmaz: {}. "
            "Várd meg, amíg a feliratkozó mindegyikhez kiírja a FUTÁS KÉSZ sort, "
            "majd futtasd újra az elemzőt.".format("; ".join(incomplete_runs))
        )

    return complete_runs, dict(duplicate_counts)


def calculate_run(
    run_id: str,
    events: List[Dict[str, Any]],
    fallback_horizon: float,
    duplicate_count: int,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Kiszámítja az alap termelési és gépállapot-mutatókat."""
    horizons = {
        float(event["simulation_horizon_min"])
        for event in events
        if "simulation_horizon_min" in event
    }
    if len(horizons) > 1:
        raise ValueError("A(z) {} futás eseményei eltérő horizontot adnak meg.".format(run_id))
    horizon = next(iter(horizons), fallback_horizon)
    if horizon <= 0:
        raise ValueError("A szimulációs horizontnak pozitívnak kell lennie.")

    arrivals: Dict[str, float] = {}
    exits: Dict[str, float] = {}
    machine_states: Dict[str, Tuple[str, float]] = {}
    state_durations: Dict[str, Dict[str, float]] = defaultdict(
        lambda: defaultdict(float)
    )
    buffer_deltas: Dict[str, Dict[float, int]] = defaultdict(
        lambda: defaultdict(int)
    )
    buffer_capacities: Dict[str, int] = {}
    run_started = next(
        (event for event in events if event["event_type"] == "run_started"), {}
    )
    measurement_start = float(run_started.get("measurement_start_min", 0.0))
    if measurement_start < 0 or measurement_start >= horizon:
        raise ValueError("A mérési szakasz kezdete a szimulációs horizonton kívül esik.")
    measurement_duration = horizon - measurement_start

    machine_processing_times = run_started.get("machine_processing_times_min", {})
    configured_buffer_capacity = run_started.get("intermediate_buffer_capacity")
    if configured_buffer_capacity is not None:
        for index in range(max(0, len(machine_processing_times) - 1)):
            buffer_capacities["B{}".format(index + 1)] = int(
                configured_buffer_capacity
            )

    for event in events:
        event_time = float(event["simulation_time_min"])
        if event_time < 0 or event_time > horizon:
            raise ValueError(
                "A(z) {} futásban az eseményidő kívül esik a horizonton.".format(run_id)
            )

        event_type = event["event_type"]
        part_id = event.get("part_id")
        if event_type == "part_arrived":
            if not part_id:
                raise ValueError("A part_arrived eseményből hiányzik a part_id.")
            if part_id in arrivals:
                raise ValueError(
                    "A(z) {} futásban a {} darab többször érkezett.".format(
                        run_id, part_id
                    )
                )
            arrivals[str(part_id)] = event_time
        elif event_type == "part_exited":
            if not part_id:
                raise ValueError("A part_exited eseményből hiányzik a part_id.")
            if part_id in exits:
                raise ValueError(
                    "A(z) {} futásban a {} darab többször lépett ki.".format(
                        run_id, part_id
                    )
                )
            exits[str(part_id)] = event_time

        elif event_type == "machine_state_changed":
            machine_id = event.get("machine_id")
            state = event.get("state")
            if not machine_id or not state:
                raise ValueError("A gépállapot-eseményből hiányzik a gép vagy az állapot.")

            machine_id = str(machine_id)
            if machine_id in machine_states:
                previous_state, previous_time = machine_states[machine_id]
                duration = max(
                    0.0,
                    min(event_time, horizon) - max(previous_time, measurement_start),
                )
                if duration < 0:
                    raise ValueError("A gépállapot-események időrendje hibás.")
                state_durations[machine_id][previous_state] += duration

            machine_states[machine_id] = (str(state), event_time)
        elif event_type == "buffer_occupancy_changed":
            buffer_id = event.get("buffer_id")
            delta = event.get("delta")
            capacity = event.get("capacity")
            if not buffer_id or delta not in (-1, 1) or capacity is None:
                raise ValueError("A pufferesemény mezői hiányosak vagy hibásak.")
            buffer_id = str(buffer_id)
            capacity = int(capacity)
            if buffer_id in buffer_capacities and buffer_capacities[buffer_id] != capacity:
                raise ValueError("A(z) {} puffer kapacitása futás közben változott.".format(buffer_id))
            buffer_capacities[buffer_id] = capacity
            buffer_deltas[buffer_id][event_time] += int(delta)

    unmatched_exits = sorted(set(exits) - set(arrivals))
    if unmatched_exits:
        raise ValueError(
            "Kilépési esemény érkezési esemény nélkül: {}".format(
                ", ".join(unmatched_exits[:5])
            )
        )

    completed_part_ids = set(exits)
    measured_exit_ids = {
        part_id
        for part_id, exit_time in exits.items()
        if measurement_start <= exit_time < horizon
    }
    flow_times = [
        exits[part_id] - arrivals[part_id]
        for part_id in measured_exit_ids
    ]
    mean_flow_time = mean(flow_times) if flow_times else None
    throughput = len(measured_exit_ids) / measurement_duration
    arrivals_in_window = sum(
        1 for arrival_time in arrivals.values() if measurement_start <= arrival_time < horizon
    )

    # A WIP az érkezések és kilépések közötti darabszám idő szerinti átlaga.
    wip = 0
    last_time = 0.0
    wip_area = 0.0
    for event in events:
        event_type = event["event_type"]
        if event_type not in ("part_arrived", "part_exited"):
            continue

        event_time = float(event["simulation_time_min"])
        if event_time < measurement_start:
            if event_type == "part_arrived":
                wip += 1
            else:
                wip -= 1
                if wip < 0:
                    raise ValueError("A kilépett darabok száma megelőzte az érkezéseket.")
            last_time = event_time
            continue

        wip_area += wip * (event_time - max(last_time, measurement_start))
        last_time = event_time
        if event_type == "part_arrived":
            wip += 1
        else:
            wip -= 1
            if wip < 0:
                raise ValueError("A kilépett darabok száma megelőzte az érkezéseket.")
    wip_area += wip * (horizon - max(last_time, measurement_start))
    average_wip = wip_area / measurement_duration

    for machine_id, (state, state_start) in machine_states.items():
        state_durations[machine_id][state] += max(
            0.0, horizon - max(state_start, measurement_start)
        )

    machine_rows = []
    scenario_id = run_started.get(
        "scenario_id", events[0].get("scenario_id", "single_run")
    )
    repetition = run_started.get("repetition", 1)
    for machine_id in sorted(state_durations):
        for state in STATE_NAMES:
            duration = state_durations[machine_id].get(state, 0.0)
            machine_rows.append(
                {
                    "run_id": run_id,
                    "scenario_id": scenario_id,
                    "repetition": repetition,
                    "capacity": configured_buffer_capacity or "",
                    "machine_id": machine_id,
                    "state": state,
                    "duration_min": round(duration, 6),
                    "measurement_share": round(duration / measurement_duration, 6),
                }
            )

    buffer_rows = []
    occupancy_rows = []
    for buffer_id in sorted(buffer_capacities):
        capacity = buffer_capacities[buffer_id]
        occupancy = 0
        last_time = 0.0
        occupancy_area = 0.0
        maximum_occupancy = 0
        maximum_occupancy_in_window = 0
        points = []

        for event_time, delta in sorted(buffer_deltas[buffer_id].items()):
            if event_time < last_time:
                raise ValueError("A(z) {} pufferesemények időrendje hibás.".format(buffer_id))
            if event_time < measurement_start:
                occupancy += delta
                if occupancy < 0 or occupancy > capacity:
                    raise ValueError(
                        "A(z) {} puffer rekonstruált foglaltsága kívül esik a kapacitáson.".format(
                            buffer_id
                        )
                    )
                maximum_occupancy = max(maximum_occupancy, occupancy)
                last_time = event_time
                continue

            if not points:
                points.append((measurement_start, occupancy))
                maximum_occupancy_in_window = occupancy
            occupancy_area += occupancy * (
                event_time - max(last_time, measurement_start)
            )
            occupancy += delta
            if occupancy < 0 or occupancy > capacity:
                raise ValueError(
                    "A(z) {} puffer rekonstruált foglaltsága kívül esik a kapacitáson.".format(
                        buffer_id
                    )
                )
            maximum_occupancy = max(maximum_occupancy, occupancy)
            maximum_occupancy_in_window = max(
                maximum_occupancy_in_window, occupancy
            )
            last_time = event_time
            points.append((event_time, occupancy))

        if not points:
            points.append((measurement_start, occupancy))
            maximum_occupancy_in_window = occupancy
        occupancy_area += occupancy * (
            horizon - max(last_time, measurement_start)
        )
        average_occupancy = occupancy_area / measurement_duration
        buffer_rows.append(
            {
                "run_id": run_id,
                "scenario_id": scenario_id,
                "repetition": repetition,
                "buffer_id": buffer_id,
                "capacity": capacity,
                "measurement_start_min": round(measurement_start, 6),
                "measurement_duration_min": round(measurement_duration, 6),
                "average_occupancy": round(average_occupancy, 6),
                "average_fill_ratio": round(average_occupancy / capacity, 6),
                "maximum_occupancy": maximum_occupancy_in_window,
                "final_occupancy": occupancy,
            }
        )
        for event_time, point_occupancy in points:
            occupancy_rows.append(
                {
                    "run_id": run_id,
                    "scenario_id": scenario_id,
                    "buffer_id": buffer_id,
                    "time_min": round(event_time, 6),
                    "occupancy": point_occupancy,
                    "capacity": capacity,
                }
            )

    little_law_estimate = (
        throughput * mean_flow_time if mean_flow_time is not None else None
    )
    summary = {
        "run_id": run_id,
        "scenario_id": scenario_id,
        "repetition": repetition,
        "buffer_capacity_each": configured_buffer_capacity or "",
        "arrival_interval_min": run_started.get("arrival_interval_min", ""),
        "measurement_start_min": round(measurement_start, 6),
        "measurement_duration_min": round(measurement_duration, 6),
        "machine_processing_times_min": json.dumps(
            machine_processing_times, ensure_ascii=False, sort_keys=True
        ),
        "simulation_horizon_min": round(horizon, 6),
        "arrivals": len(arrivals),
        "arrivals_in_measurement_window": arrivals_in_window,
        "completed_parts": len(exits),
        "completed_in_measurement_window": len(measured_exit_ids),
        "unfinished_at_horizon": len(set(arrivals) - completed_part_ids),
        "throughput_parts_per_min": round(throughput, 6),
        "mean_flow_time_min": (
            round(mean_flow_time, 6) if mean_flow_time is not None else ""
        ),
        "average_wip": round(average_wip, 6),
        "little_law_estimated_wip": (
            round(little_law_estimate, 6)
            if little_law_estimate is not None
            else ""
        ),
        "wip_minus_little_law_estimate": (
            round(average_wip - little_law_estimate, 6)
            if little_law_estimate is not None
            else ""
        ),
        "duplicate_mqtt_events_removed": duplicate_count,
    }
    return summary, machine_rows, buffer_rows, occupancy_rows


def write_csv(path: Path, rows: List[Dict[str, Any]], fieldnames: List[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as output_file:
        writer = csv.DictWriter(output_file, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def build_comparison_rows(summaries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Kapacitás és érkezési forgatókönyv szerint összevonja az ismétléseket."""
    grouped = defaultdict(list)
    group_fields = (
        "scenario_id",
        "buffer_capacity_each",
        "arrival_interval_min",
        "machine_processing_times_min",
        "measurement_start_min",
        "measurement_duration_min",
    )
    metric_fields = {
        "throughput_parts_per_min": "mean_throughput_parts_per_min",
        "mean_flow_time_min": "mean_flow_time_min",
        "average_wip": "mean_average_wip",
        "little_law_estimated_wip": "mean_little_law_estimated_wip",
        "wip_minus_little_law_estimate": "mean_wip_minus_little_law_estimate",
    }

    for summary in summaries:
        key = tuple(summary[field] for field in group_fields)
        grouped[key].append(summary)

    rows = []
    for key, group in sorted(
        grouped.items(), key=lambda item: tuple(str(value) for value in item[0])
    ):
        row = dict(zip(group_fields, key))
        row["run_count"] = len(group)
        for metric, output_field in metric_fields.items():
            values = [
                float(item[metric])
                for item in group
                if item.get(metric, "") not in ("", None)
            ]
            row[output_field] = round(mean(values), 6) if values else ""
        rows.append(row)
    return rows


def main() -> None:
    config = load_config()
    default_input = PROJECT_DIR / config["mqtt"].get(
        "log_file", "logs/mqtt_events.jsonl"
    )
    parser = argparse.ArgumentParser(
        description="A gyártósor MQTT-eseménynaplójának alapösszesítése."
    )
    parser.add_argument("--input", type=Path, default=default_input)
    parser.add_argument("--output-dir", type=Path, default=PROJECT_DIR / "analysis")
    args = parser.parse_args()

    try:
        runs, duplicate_counts = read_runs(args.input)
        if not runs:
            raise ValueError("Az eseménynapló nem tartalmaz feldolgozható futást.")

        summaries = []
        machine_rows = []
        buffer_rows = []
        occupancy_rows = []
        fallback_horizon = float(config["simulation_horizon"])
        for run_id, events in sorted(runs.items()):
            summary, per_machine, per_buffer, occupancy_points = calculate_run(
                run_id,
                events,
                fallback_horizon,
                duplicate_counts.get(run_id, 0),
            )
            summaries.append(summary)
            machine_rows.extend(per_machine)
            buffer_rows.extend(per_buffer)
            occupancy_rows.extend(occupancy_points)

        write_csv(
            args.output_dir / "run_metrics.csv",
            summaries,
            [
                "run_id",
                "scenario_id",
                "repetition",
                "buffer_capacity_each",
                "arrival_interval_min",
                "measurement_start_min",
                "measurement_duration_min",
                "machine_processing_times_min",
                "simulation_horizon_min",
                "arrivals",
                "arrivals_in_measurement_window",
                "completed_parts",
                "completed_in_measurement_window",
                "unfinished_at_horizon",
                "throughput_parts_per_min",
                "mean_flow_time_min",
                "average_wip",
                "little_law_estimated_wip",
                "wip_minus_little_law_estimate",
                "duplicate_mqtt_events_removed",
            ],
        )
        comparison_rows = build_comparison_rows(summaries)
        write_csv(
            args.output_dir / "comparison_metrics.csv",
            comparison_rows,
            [
                "scenario_id",
                "buffer_capacity_each",
                "arrival_interval_min",
                "machine_processing_times_min",
                "measurement_start_min",
                "measurement_duration_min",
                "run_count",
                "mean_throughput_parts_per_min",
                "mean_flow_time_min",
                "mean_average_wip",
                "mean_little_law_estimated_wip",
                "mean_wip_minus_little_law_estimate",
            ],
        )
        write_csv(
            args.output_dir / "machine_state_durations.csv",
            machine_rows,
            [
                "run_id",
                "scenario_id",
                "repetition",
                "capacity",
                "machine_id",
                "state",
                "duration_min",
                "measurement_share",
            ],
        )
        write_csv(
            args.output_dir / "buffer_metrics.csv",
            buffer_rows,
            [
                "run_id",
                "scenario_id",
                "repetition",
                "buffer_id",
                "capacity",
                "measurement_start_min",
                "measurement_duration_min",
                "average_occupancy",
                "average_fill_ratio",
                "maximum_occupancy",
                "final_occupancy",
            ],
        )
        write_csv(
            args.output_dir / "buffer_occupancy.csv",
            occupancy_rows,
            ["run_id", "scenario_id", "buffer_id", "time_min", "occupancy", "capacity"],
        )
    except (FileNotFoundError, ValueError) as exc:
        raise SystemExit(str(exc)) from exc

    print("Feldolgozott futások: {}".format(len(summaries)))
    print("Mutatók: {}".format(args.output_dir / "run_metrics.csv"))
    print("Kapacitás-összehasonlítás: {}".format(args.output_dir / "comparison_metrics.csv"))
    print("Gépállapot-idők: {}".format(args.output_dir / "machine_state_durations.csv"))
    print("Puffer mutatók: {}".format(args.output_dir / "buffer_metrics.csv"))
    print("Puffer idősort: {}".format(args.output_dir / "buffer_occupancy.csv"))
    print(
        "A Little-törvény oszlopa véges futási időre számolt összevetés, "
        "nem önmagában vett megfelelőségi bizonyíték."
    )


if __name__ == "__main__":
    main()
