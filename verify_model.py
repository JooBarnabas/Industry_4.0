"""Ellenőrző esetek a gépállapotokhoz és a véges pufferekhez.

A script MQTT-broker nélkül fut. Valódi MQTT-kézbesítést a feliratkozó és a
szimulátor együtt indításával kell ellenőrizni; a README tartalmazza a lépéseket.
"""

import copy
from collections import defaultdict

from model import load_config, run_simulation


class CapturingPublisher:
    """Memóriában gyűjti a modell eseményeit az ellenőrző esethez."""

    def __init__(self):
        self.events = []

    def publish(self, event):
        self.events.append(dict(event))


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def verify_buffer_capacity(events, capacity):
    deltas = defaultdict(lambda: defaultdict(int))
    for event in events:
        if event["event_type"] == "buffer_occupancy_changed":
            deltas[event["buffer_id"]][event["simulation_time_min"]] += event["delta"]

    for buffer_id, changes in deltas.items():
        occupancy = 0
        for timestamp, delta in sorted(changes.items()):
            occupancy += delta
            require(
                0 <= occupancy <= capacity,
                "{} foglaltsága {} időpontban {} darab lett.".format(
                    buffer_id, timestamp, occupancy
                ),
            )


def main() -> None:
    config = copy.deepcopy(load_config())
    config["scenario_id"] = "verification"
    config["event_origin"] = "verification"
    config["simulation_horizon"] = 40.0
    config["arrival_interval"] = 2.0
    config["intermediate_buffer_capacity"] = 1
    config["mqtt"]["enabled"] = False
    config["machines"] = [
        {"id": "M1", "processing_time": 1.0},
        {"id": "M2", "processing_time": 5.0},
        {"id": "M3", "processing_time": 1.0},
    ]

    publisher = CapturingPublisher()
    run_simulation(config, publisher=publisher)
    events = publisher.events

    blocked_events = [
        event
        for event in events
        if event["event_type"] == "machine_state_changed"
        and event.get("state") == "BLOCKED"
    ]
    require(blocked_events, "A véges puffer nem váltott ki blokkolt gépállapotot.")

    allowed_transitions = {
        "STARVED": {"WORKING"},
        "WORKING": {"STARVED", "BLOCKED"},
        "BLOCKED": {"STARVED"},
    }
    last_states = {}
    for event in events:
        if event["event_type"] != "machine_state_changed":
            continue
        machine_id = event["machine_id"]
        state = event["state"]
        previous = last_states.get(machine_id)
        if previous is None:
            require(state == "STARVED", "A gép nem STARVED állapottal indult.")
        else:
            require(
                state in allowed_transitions[previous],
                "Érvénytelen gépállapot-váltás: {} -> {} ({})".format(
                    previous, state, machine_id
                ),
            )
        last_states[machine_id] = state

    starts = {}
    processing_times = {
        machine["id"]: machine["processing_time"] for machine in config["machines"]
    }
    for event in events:
        key = (event.get("machine_id"), event.get("part_id"))
        event_time = event["simulation_time_min"]
        if event["event_type"] == "processing_started":
            require(key not in starts, "A gép ugyanazt a darabot kétszer kezdte megmunkálni.")
            starts[key] = event_time
        elif event["event_type"] == "processing_completed":
            require(key in starts, "Megmunkálás-befejezés kezdeti esemény nélkül.")
            elapsed = event_time - starts.pop(key)
            require(
                abs(elapsed - processing_times[key[0]]) < 1e-6,
                "A megmunkálási idő nem egyezik a beállított idővel.",
            )

    resolved_block = any(
        any(
            event["event_type"] == "part_transferred"
            and event.get("machine_id") == blocked.get("machine_id")
            and event.get("part_id") == blocked.get("part_id")
            and event["simulation_time_min"] >= blocked["simulation_time_min"]
            for event in events
        )
        for blocked in blocked_events
    )
    require(
        resolved_block,
        "A blokkolt gép nem adta tovább a kész darabot a pufferhely felszabadulása után.",
    )

    event_types = {event["event_type"] for event in events}
    for required_type in (
        "part_arrived",
        "processing_started",
        "processing_completed",
        "part_transferred",
        "part_exited",
    ):
        require(required_type in event_types, "Hiányzó modell-eseménytípus: {}".format(required_type))

    for required_state in ("STARVED", "WORKING", "BLOCKED"):
        require(
            any(
                event["event_type"] == "machine_state_changed"
                and event.get("state") == required_state
                for event in events
            ),
            "Nem jelent meg a(z) {} gépállapot.".format(required_state),
        )

    verify_buffer_capacity(events, config["intermediate_buffer_capacity"])
    print("Sikeres modell-ellenőrző esetek: érkezés, megmunkálás, átadás, kilépés és pufferblokkolás.")


if __name__ == "__main__":
    main()
