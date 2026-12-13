"""Összehasonlító ábrák készítése az elemző CSV-fájljaiból."""

import argparse
import csv
from collections import defaultdict
from pathlib import Path
from statistics import mean
from typing import Dict, List, Tuple

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt


PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_ANALYSIS_DIR = PROJECT_DIR / "analysis"
SCENARIO_LABELS = {
    "stable": "Stabil terhelés",
    "overloaded": "Túlterhelt terhelés",
}


def read_csv(path: Path) -> List[Dict[str, str]]:
    if not path.exists():
        raise FileNotFoundError("Hiányzó elemzési fájl: {}".format(path))
    with path.open("r", encoding="utf-8-sig", newline="") as input_file:
        return list(csv.DictReader(input_file))


def aggregate(
    rows: List[Dict[str, str]],
    x_key: str,
    y_key: str,
    group_keys: Tuple[str, ...],
) -> Dict[Tuple[str, ...], Dict[int, float]]:
    values = defaultdict(list)
    for row in rows:
        try:
            x_value = int(row[x_key])
            y_value = float(row[y_key])
        except (KeyError, TypeError, ValueError):
            continue
        group = tuple(row.get(key, "") for key in group_keys)
        values[(group, x_value)].append(y_value)

    result = defaultdict(dict)
    for (group, x_value), y_values in values.items():
        result[group][x_value] = mean(y_values)
    return dict(result)


def scenario_label(scenario_id: str) -> str:
    return SCENARIO_LABELS.get(scenario_id, scenario_id)


def plot_performance(rows: List[Dict[str, str]], output_dir: Path) -> None:
    metrics = [
        ("throughput_parts_per_min", "Áteresztés (darab/perc)"),
        ("mean_flow_time_min", "Átlagos átfutási idő (perc)"),
        ("average_wip", "Időátlagos WIP (darab)"),
    ]
    fig, axes = plt.subplots(1, 3, figsize=(15, 4.8))

    for axis, (metric, ylabel) in zip(axes, metrics):
        grouped = aggregate(rows, "buffer_capacity_each", metric, ("scenario_id",))
        for (scenario_id,), capacity_values in sorted(grouped.items()):
            x_values = sorted(capacity_values)
            y_values = [capacity_values[x] for x in x_values]
            axis.plot(
                x_values,
                y_values,
                marker="o",
                linewidth=2,
                label=scenario_label(scenario_id),
            )
        axis.set_xlabel("Köztes pufferek kapacitása (darab)")
        axis.set_ylabel(ylabel)
        capacities = {
            int(row["buffer_capacity_each"])
            for row in rows
            if row.get("buffer_capacity_each", "")
        }
        axis.set_xticks(sorted(capacities))
        axis.grid(True, alpha=0.3)
        axis.legend()

    fig.suptitle("Gyártósor-mutatók a pufferkapacitás függvényében")
    fig.tight_layout()
    fig.savefig(output_dir / "performance_vs_buffer_capacity.png", dpi=300)
    plt.close(fig)


def plot_machine_states(rows: List[Dict[str, str]], output_dir: Path) -> None:
    machine_ids = sorted({row["machine_id"] for row in rows})
    state_order = ("WORKING", "STARVED", "BLOCKED")
    fig, axes = plt.subplots(
        len(machine_ids), 1,
        figsize=(8.5, max(4.0, 3.0 * len(machine_ids))),
        squeeze=False,
    )

    for axis, machine_id in zip(axes[:, 0], machine_ids):
        machine_rows = [row for row in rows if row["machine_id"] == machine_id]
        grouped = aggregate(
            machine_rows,
            "capacity",
            "duration_min",
            ("scenario_id", "state"),
        )
        for scenario_id in sorted({row["scenario_id"] for row in machine_rows}):
            for state in state_order:
                capacity_values = grouped.get((scenario_id, state), {})
                if not capacity_values:
                    continue
                x_values = sorted(capacity_values)
                axis.plot(
                    x_values,
                    [capacity_values[x] for x in x_values],
                    marker="o",
                    label="{} – {}".format(scenario_label(scenario_id), state),
                )
        axis.set_title("{} gép".format(machine_id))
        axis.set_xlabel("Köztes pufferek kapacitása (darab)")
        axis.set_ylabel("Idő (perc)")
        axis.grid(True, alpha=0.3)
        axis.legend(ncol=2)

    fig.suptitle("Gépállapotok időtartama pufferkapacitás szerint")
    fig.tight_layout()
    fig.savefig(output_dir / "machine_states_vs_buffer_capacity.png", dpi=300)
    plt.close(fig)


def plot_buffer_inventory(rows: List[Dict[str, str]], output_dir: Path) -> None:
    buffer_ids = sorted({row["buffer_id"] for row in rows})
    fig, axes = plt.subplots(
        len(buffer_ids), 1,
        figsize=(8.5, max(4.0, 3.2 * len(buffer_ids))),
        squeeze=False,
    )

    for axis, buffer_id in zip(axes[:, 0], buffer_ids):
        buffer_rows = [row for row in rows if row["buffer_id"] == buffer_id]
        grouped = aggregate(
            buffer_rows,
            "capacity",
            "average_occupancy",
            ("scenario_id",),
        )
        for (scenario_id,), capacity_values in sorted(grouped.items()):
            x_values = sorted(capacity_values)
            axis.plot(
                x_values,
                [capacity_values[x] for x in x_values],
                marker="o",
                label=scenario_label(scenario_id),
            )
        axis.set_title("{} puffer".format(buffer_id))
        axis.set_xlabel("Pufferkapacitás (darab)")
        axis.set_ylabel("Átlagos készlet (darab)")
        axis.grid(True, alpha=0.3)
        axis.legend()

    fig.suptitle("Pufferkészlet a pufferkapacitás függvényében")
    fig.tight_layout()
    fig.savefig(output_dir / "buffer_inventory_vs_capacity.png", dpi=300)
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Diagramok készítése a futások összehasonlító CSV-fájljaiból."
    )
    parser.add_argument("--analysis-dir", type=Path, default=DEFAULT_ANALYSIS_DIR)
    args = parser.parse_args()

    try:
        run_metrics = read_csv(args.analysis_dir / "run_metrics.csv")
        machine_states = read_csv(args.analysis_dir / "machine_state_durations.csv")
        buffer_metrics = read_csv(args.analysis_dir / "buffer_metrics.csv")
        if not run_metrics or not machine_states or not buffer_metrics:
            raise ValueError("Az elemzési CSV-k valamelyike üres.")

        plot_performance(run_metrics, args.analysis_dir)
        plot_machine_states(machine_states, args.analysis_dir)
        plot_buffer_inventory(buffer_metrics, args.analysis_dir)
    except (FileNotFoundError, ValueError) as exc:
        raise SystemExit(str(exc)) from exc

    print("Az ábrák mentési helye: {}".format(args.analysis_dir))


if __name__ == "__main__":
    main()
