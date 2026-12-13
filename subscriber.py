"""Feliratkozik a gyártósor MQTT-eseményeire, és háttérszálon JSONL-be naplózza őket."""

import json
import queue
import threading
import time
from pathlib import Path

from paho.mqtt import client as mqtt
from paho.mqtt.enums import CallbackAPIVersion


PROJECT_DIR = Path(__file__).resolve().parent
CONFIG_PATH = PROJECT_DIR / "config.json"
STOP_WRITER = object()


def load_config():
    with CONFIG_PATH.open("r", encoding="utf-8") as config_file:
        return json.load(config_file)


def write_events(message_queue, log_path: Path, expected_runs: int) -> None:
    """A gyors MQTT callbackből érkező üzeneteket sorrendben naplózza."""
    started_runs = set()
    finished_runs = set()

    with log_path.open("a", encoding="utf-8", buffering=1) as log_file:
        while True:
            queued_message = message_queue.get()
            try:
                if queued_message is STOP_WRITER:
                    break

                topic, payload = queued_message
                try:
                    event = json.loads(payload.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    print("Hibás JSON-üzenet érkezett a(z) {} témán.".format(topic))
                    continue

                if not isinstance(event, dict):
                    print("Az MQTT-üzenet gyökéreleme nem JSON-objektum.")
                    continue

                log_file.write(json.dumps(event, ensure_ascii=False) + "\n")
                event_type = event.get("event_type")
                run_id = event.get("run_id", "ismeretlen")

                if event_type == "run_started":
                    started_runs.add(run_id)
                    print(
                        "FUTÁS INDULT run_id={} ({}/{})".format(
                            run_id, len(started_runs), expected_runs
                        )
                    )
                elif event_type == "run_finished":
                    finished_runs.add(run_id)
                    log_file.flush()
                    print(
                        "FUTÁS KÉSZ run_id={} — {} befejezett futás a {}-ból".format(
                            run_id, len(finished_runs), expected_runs
                        )
                    )
            finally:
                message_queue.task_done()

        log_file.flush()


def main() -> None:
    config = load_config()
    mqtt_config = config["mqtt"]
    topic = mqtt_config["topic"]
    qos = int(mqtt_config.get("qos", 1))
    log_path = PROJECT_DIR / mqtt_config.get("log_file", "logs/mqtt_events.jsonl")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    experiment = config.get("experiment", {})
    expected_runs = (
        len(experiment.get("buffer_capacities", []))
        * len(experiment.get("arrival_scenarios", []))
        * int(experiment.get("repetitions", 1))
    )

    messages = queue.Queue()
    writer = threading.Thread(
        target=write_events,
        args=(messages, log_path, expected_runs),
        name="mqtt-event-log-writer",
    )
    writer.start()

    connected = threading.Event()
    subscription_ready = threading.Event()
    callback_errors = []

    client = mqtt.Client(
        callback_api_version=CallbackAPIVersion.VERSION2,
        client_id="ipar4-line-subscriber",
    )

    def on_connect(client, userdata, connect_flags, reason_code, properties):
        if reason_code.is_failure:
            callback_errors.append("A broker elutasította a kapcsolatot: {}".format(reason_code))
            connected.set()
            subscription_ready.set()
            return

        connected.set()
        result, _message_id = client.subscribe(topic, qos=qos)
        if result != mqtt.MQTT_ERR_SUCCESS:
            callback_errors.append(
                "A feliratkozási kérés hibakódja: {}".format(result)
            )
            subscription_ready.set()

    def on_subscribe(client, userdata, message_id, reason_codes, properties):
        if any(reason_code.is_failure for reason_code in reason_codes):
            callback_errors.append("A broker elutasította az MQTT-feliratkozást.")
        else:
            print("Feliratkozva erre a témára: {}".format(topic))
            print("Eseménynapló: {}".format(log_path))
        subscription_ready.set()

    def on_message(client, userdata, message):
        # A callback ne végezzen lassú fájlműveletet vagy konzolra írást:
        # különben a broker sorba állíthatja vagy eldobhatja a későbbi QoS 1 üzeneteket.
        messages.put((message.topic, bytes(message.payload)))

    client.on_connect = on_connect
    client.on_subscribe = on_subscribe
    client.on_message = on_message

    loop_started = False
    try:
        try:
            client.connect(
                mqtt_config["host"],
                int(mqtt_config["port"]),
                int(mqtt_config.get("keepalive_seconds", 30)),
            )
        except OSError as exc:
            raise SystemExit(
                "Nem érhető el az MQTT-broker. Indítsd el vagy ellenőrizd a Mosquitto brokert."
            ) from exc

        client.loop_start()
        loop_started = True

        timeout = float(mqtt_config.get("connect_timeout_seconds", 8))
        if not connected.wait(timeout):
            raise SystemExit("Az MQTT-broker nem válaszolt időben.")
        if callback_errors:
            raise SystemExit(callback_errors[-1])
        if not subscription_ready.wait(timeout):
            raise SystemExit("A broker nem igazolta vissza a feliratkozást időben.")
        if callback_errors:
            raise SystemExit(callback_errors[-1])

        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            print("A feliratkozó leáll; a már fogadott eseményeket még naplózza.")
    finally:
        if loop_started:
            client.disconnect()
            client.loop_stop()
        messages.put(STOP_WRITER)
        messages.join()
        writer.join()


if __name__ == "__main__":
    main()
