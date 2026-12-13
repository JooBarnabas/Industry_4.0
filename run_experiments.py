"""Pufferkapacitás-változatok futtatása azonos feltételek mellett."""

import copy
import math

from model import load_config, run_simulation
from mqtt_transport import MqttEventPublisher


def main() -> None:
    config = load_config()
    experiment = config.get("experiment", {})
    capacities = experiment.get("buffer_capacities", [])
    scenarios = experiment.get("arrival_scenarios", [])
    raw_repetitions = experiment.get("repetitions", 1)
    experiment_horizon = float(
        experiment.get("simulation_horizon", config["simulation_horizon"])
    )
    warmup_time = float(experiment.get("warmup_time_min", 0.0))

    if not capacities or not scenarios:
        raise SystemExit(
            "A config.json fájlban add meg az experiment.buffer_capacities és "
            "experiment.arrival_scenarios értékeit."
        )
    if (
        not isinstance(raw_repetitions, int)
        or isinstance(raw_repetitions, bool)
        or raw_repetitions < 1
    ):
        raise SystemExit("Az experiment.repetitions pozitív egész szám legyen.")
    repetitions = raw_repetitions
    if (
        not math.isfinite(experiment_horizon)
        or not math.isfinite(warmup_time)
        or experiment_horizon <= warmup_time
        or warmup_time < 0
    ):
        raise SystemExit(
            "A bemelegítési időnek 0 és a szimulációs horizont közé kell esnie."
        )
    checked_capacities = []
    for capacity in capacities:
        if (
            not isinstance(capacity, int)
            or isinstance(capacity, bool)
            or capacity < 1
        ):
            raise SystemExit("A pufferkapacitások pozitív egészek legyenek.")
        checked_capacities.append(capacity)
    if len(set(checked_capacities)) != len(checked_capacities):
        raise SystemExit("A pufferkapacitások ne tartalmazzanak ismétlődést.")

    scenario_ids = set()
    for scenario in scenarios:
        if not isinstance(scenario, dict):
            raise SystemExit("Minden érkezési forgatókönyv objektum legyen.")
        scenario_id = str(scenario.get("scenario_id", "")).strip()
        try:
            arrival_interval = float(scenario["arrival_interval"])
        except (KeyError, TypeError, ValueError):
            raise SystemExit("Minden forgatókönyvhöz számszerű arrival_interval kell.")
        if not scenario_id or scenario_id in scenario_ids:
            raise SystemExit("A forgatókönyv-azonosítók legyenek egyediek és nem üresek.")
        if not math.isfinite(arrival_interval) or arrival_interval <= 0:
            raise SystemExit("Az érkezési időköz véges, pozitív szám legyen.")
        scenario_ids.add(scenario_id)
    if not config.get("mqtt", {}).get("enabled", False):
        raise SystemExit(
            "Az összehasonlító futtatáshoz kapcsold be az MQTT-t és indítsd el a brokert."
        )

    publisher = MqttEventPublisher(config["mqtt"])
    run_count = 0
    try:
        for scenario in scenarios:
            scenario_id = str(scenario["scenario_id"])
            arrival_interval = float(scenario["arrival_interval"])
            for capacity in capacities:
                for repetition in range(1, repetitions + 1):
                    run_config = copy.deepcopy(config)
                    run_config["scenario_id"] = scenario_id
                    run_config["repetition"] = repetition
                    run_config["arrival_interval"] = arrival_interval
                    run_config["intermediate_buffer_capacity"] = capacity
                    run_config["simulation_horizon"] = experiment_horizon
                    run_config["warmup_time_min"] = warmup_time

                    print(
                        "Futtatás: forgatókönyv={}, pufferkapacitás={}, "
                        "ismétlés={}".format(scenario_id, capacity, repetition)
                    )
                    run_simulation(run_config, publisher=publisher)
                    run_count += 1
    finally:
        publisher.close()

    print("Befejezett futások: {}".format(run_count))
    print("Következő lépésként futtasd: python analyze_events.py")


if __name__ == "__main__":
    main()
