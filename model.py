"""A diszkrét eseményű gyártósor-modell és MQTT-eseményforrás."""

import json
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import simpy

from mqtt_transport import MqttEventPublisher


PROJECT_DIR = Path(__file__).resolve().parent
CONFIG_PATH = PROJECT_DIR / "config.json"


def load_config(path: Path = CONFIG_PATH) -> Dict[str, Any]:
    """Beolvassa és ellenőrzi a modell JSON-konfigurációját."""
    with path.open("r", encoding="utf-8") as config_file:
        config = json.load(config_file)

    if config.get("time_unit") != "min":
        raise ValueError("Ebben a blokkban az időegységnek 'min'-nek kell lennie.")
    if config.get("simulation_horizon", 0) <= 0:
        raise ValueError("A simulation_horizon értékének pozitívnak kell lennie.")
    if config.get("arrival_interval", 0) <= 0:
        raise ValueError("Az arrival_interval értékének pozitívnak kell lennie.")
    if config.get("intermediate_buffer_capacity", 0) <= 0:
        raise ValueError("A köztes pufferek kapacitása legalább 1 darab legyen.")

    machines = config.get("machines", [])
    if len(machines) < 2:
        raise ValueError("Legalább két gép szükséges a gyártósorhoz.")

    machine_ids = set()
    for machine in machines:
        machine_id = machine.get("id")
        processing_time = machine.get("processing_time", 0)
        if not machine_id or machine_id in machine_ids:
            raise ValueError("Minden gépnek egyedi, nem üres azonosító kell.")
        if processing_time <= 0:
            raise ValueError("Minden megmunkálási időnek pozitívnak kell lennie.")
        machine_ids.add(machine_id)

    input_capacity = config.get("input_queue_capacity")
    if input_capacity is not None and input_capacity <= 0:
        raise ValueError(
            "A bemeneti sor kapacitása legyen null (korlátlan) vagy pozitív szám."
        )

    mqtt_config = config.get("mqtt", {})
    if mqtt_config.get("enabled", False):
        if not mqtt_config.get("host") or not mqtt_config.get("topic"):
            raise ValueError("Az MQTT host és topic mezője nem lehet üres.")
        if not 1 <= int(mqtt_config.get("port", 0)) <= 65535:
            raise ValueError("Az MQTT portnak 1 és 65535 közé kell esnie.")
        if int(mqtt_config.get("qos", 1)) not in (0, 1, 2):
            raise ValueError("Az MQTT QoS értéke csak 0, 1 vagy 2 lehet.")

    return config


class ProductionLine:
    """Sorba kapcsolt gépek és a közöttük lévő véges kapacitású pufferek."""

    def __init__(
        self,
        env: simpy.Environment,
        config: Dict[str, Any],
        publisher: Optional[MqttEventPublisher] = None,
    ) -> None:
        self.env = env
        self.config = config
        self.publisher = publisher
        self.simulation_horizon = float(config["simulation_horizon"])
        self.scenario_id = config.get("scenario_id", "single_run")
        self.run_id = uuid.uuid4().hex[:12]
        self.event_number = 0
        self.created_parts = 0
        self.completed_parts = 0

        input_capacity = config.get("input_queue_capacity")
        if input_capacity is None:
            self.input_queue = simpy.Store(env)
        else:
            self.input_queue = simpy.Store(env, capacity=input_capacity)

        buffer_capacity = config["intermediate_buffer_capacity"]
        machine_specs = config["machines"]
        self.buffers = [
            simpy.Store(env, capacity=buffer_capacity)
            for _ in range(len(machine_specs) - 1)
        ]

        self.machines: List[Machine] = []
        for index, machine_spec in enumerate(machine_specs):
            input_store = self.input_queue if index == 0 else self.buffers[index - 1]
            output_store = self.buffers[index] if index < len(self.buffers) else None
            input_buffer_id = "B{}".format(index) if index > 0 else None
            buffer_id = "B{}".format(index + 1) if output_store is not None else None
            next_machine_id = (
                machine_specs[index + 1]["id"]
                if index + 1 < len(machine_specs)
                else None
            )
            machine = Machine(
                env=env,
                line=self,
                machine_id=machine_spec["id"],
                processing_time=float(machine_spec["processing_time"]),
                input_store=input_store,
                output_store=output_store,
                input_buffer_id=input_buffer_id,
                buffer_id=buffer_id,
                next_machine_id=next_machine_id,
            )
            self.machines.append(machine)
            env.process(machine.run())

        env.process(self.generate_parts())
        self.emit_event(
            "run_started",
            scenario_id=self.scenario_id,
            repetition=int(config.get("repetition", 1)),
            arrival_interval_min=float(config["arrival_interval"]),
            intermediate_buffer_capacity=int(buffer_capacity),
            measurement_start_min=float(config.get("warmup_time_min", 0.0)),
            machine_processing_times_min={
                machine["id"]: float(machine["processing_time"])
                for machine in machine_specs
            },
            input_queue_capacity=config.get("input_queue_capacity"),
            first_arrival_at_zero=bool(config.get("first_arrival_at_zero", True)),
        )

    def emit_event(self, event_type: str, **details: Any) -> None:
        """Az eseményt konzolra írja és – ha aktív – MQTT-n publikálja."""
        self.event_number += 1
        event = {
            "schema_version": 1,
            "run_id": self.run_id,
            "event_id": "{}-{:06d}".format(self.run_id, self.event_number),
            "simulation_time_min": round(float(self.env.now), 6),
            "simulation_horizon_min": self.simulation_horizon,
            "event_type": event_type,
            "origin": self.config.get("event_origin", "simulated_process"),
            "scenario_id": self.scenario_id,
        }
        event.update(details)

        print(
            "[t={:7.2f} min] {}".format(
                self.env.now,
                json.dumps(event, ensure_ascii=False, separators=(",", ":")),
            )
        )
        if self.publisher is not None:
            self.publisher.publish(event)

    def generate_parts(self):
        """A munkadarabokat a szimulált érkezési ütem szerint adagolja."""
        interval = float(self.config["arrival_interval"])
        if not self.config.get("first_arrival_at_zero", True):
            yield self.env.timeout(interval)

        while True:
            self.created_parts += 1
            part_id = "P{:04d}".format(self.created_parts)
            yield self.input_queue.put(part_id)
            self.emit_event(
                "part_arrived",
                part_id=part_id,
                source_id="arrival_source",
                input_queue_occupancy=len(self.input_queue.items),
            )
            yield self.env.timeout(interval)

    def complete_part(self, machine_id: str, part_id: str) -> None:
        """A kész darab kilép a rendszerből az utolsó gép után."""
        self.completed_parts += 1
        self.emit_event(
            "part_exited",
            machine_id=machine_id,
            part_id=part_id,
        )


class Machine:
    """Egy gép, amely egyszerre egy munkadarabot dolgoz fel."""

    def __init__(
        self,
        env: simpy.Environment,
        line: ProductionLine,
        machine_id: str,
        processing_time: float,
        input_store: simpy.Store,
        output_store: Optional[simpy.Store],
        input_buffer_id: Optional[str],
        buffer_id: Optional[str],
        next_machine_id: Optional[str],
    ) -> None:
        self.env = env
        self.line = line
        self.machine_id = machine_id
        self.processing_time = processing_time
        self.input_store = input_store
        self.output_store = output_store
        self.input_buffer_id = input_buffer_id
        self.buffer_id = buffer_id
        self.next_machine_id = next_machine_id
        self.state: Optional[str] = None

    def set_state(self, new_state: str, part_id: Optional[str] = None) -> None:
        """Állapotváltást alakít strukturált eseménnyé."""
        if self.state == new_state:
            return

        self.state = new_state
        self.line.emit_event(
            "machine_state_changed",
            machine_id=self.machine_id,
            state=new_state,
            part_id=part_id,
        )

    def run(self):
        """Várakozás, megmunkálás és továbbítás ciklusa."""
        self.set_state("STARVED")

        while True:
            part_id = yield self.input_store.get()
            if self.input_buffer_id is not None:
                self.line.emit_event(
                    "buffer_occupancy_changed",
                    buffer_id=self.input_buffer_id,
                    delta=-1,
                    occupancy_observed=len(self.input_store.items),
                    capacity=self.input_store.capacity,
                    change="part_removed",
                    machine_id=self.machine_id,
                    part_id=part_id,
                )
            self.set_state("WORKING", part_id)
            self.line.emit_event(
                "processing_started",
                machine_id=self.machine_id,
                part_id=part_id,
                processing_time_min=self.processing_time,
            )

            yield self.env.timeout(self.processing_time)
            self.line.emit_event(
                "processing_completed",
                machine_id=self.machine_id,
                part_id=part_id,
            )

            if self.output_store is None:
                self.line.complete_part(self.machine_id, part_id)
            else:
                if len(self.output_store.items) >= self.output_store.capacity:
                    self.set_state("BLOCKED", part_id)

                # Tele puffer esetén a put addig vár, amíg hely nem szabadul fel.
                yield self.output_store.put(part_id)
                self.line.emit_event(
                    "buffer_occupancy_changed",
                    buffer_id=self.buffer_id,
                    delta=1,
                    occupancy_observed=len(self.output_store.items),
                    capacity=self.output_store.capacity,
                    change="part_added",
                    machine_id=self.machine_id,
                    part_id=part_id,
                )
                self.line.emit_event(
                    "part_transferred",
                    machine_id=self.machine_id,
                    next_machine_id=self.next_machine_id,
                    part_id=part_id,
                    buffer_id=self.buffer_id,
                    buffer_occupancy=len(self.output_store.items),
                    buffer_capacity=self.output_store.capacity,
                )

            self.set_state("STARVED")


def run_simulation(
    config: Dict[str, Any],
    publisher: Optional[MqttEventPublisher] = None,
) -> ProductionLine:
    """Egy konfigurációt lefuttat, és visszaadja a kész sormodellt."""
    env = simpy.Environment()
    line = ProductionLine(env, config, publisher=publisher)
    env.run(until=float(config["simulation_horizon"]))
    line.emit_event(
        "run_finished",
        created_parts=line.created_parts,
        completed_parts=line.completed_parts,
    )
    return line


def main() -> None:
    config = load_config()
    mqtt_config = config.get("mqtt", {})
    publisher = None

    try:
        if mqtt_config.get("enabled", False):
            publisher = MqttEventPublisher(mqtt_config)
        line = run_simulation(config, publisher=publisher)
    except (ConnectionError, TimeoutError) as exc:
        raise SystemExit(str(exc)) from exc
    finally:
        if publisher is not None:
            publisher.close()

    print("\nSzimuláció vége: {:.2f} {}".format(
        config["simulation_horizon"], config["time_unit"]
    ))
    print("Érkezett munkadarabok: {}".format(line.created_parts))
    print("A sorból kilépett kész darabok: {}".format(line.completed_parts))
    print("Végső gépállapotok:")
    for machine in line.machines:
        print("  {}: {}".format(machine.machine_id, machine.state))


if __name__ == "__main__":
    main()
