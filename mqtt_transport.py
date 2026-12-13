"""MQTT-kapcsolat a szimuláció eseményeinek publikálásához."""

import json
import threading
import time
from typing import Any, Dict, List

from paho.mqtt import client as mqtt
from paho.mqtt.enums import CallbackAPIVersion


class MqttEventPublisher:
    """QoS 1 publisher; a broker visszaigazolásáig vár, nem a feliratkozó naplózásáig."""

    def __init__(self, config: Dict[str, Any]) -> None:
        self.topic = config["topic"]
        self.qos = int(config.get("qos", 1))
        self.publish_timeout = float(config.get("publish_timeout_seconds", 20))
        self._connected = threading.Event()
        self._connection_error = None
        self._pending_messages: List[Any] = []
        self._closed = False

        self.client = mqtt.Client(
            callback_api_version=CallbackAPIVersion.VERSION2,
            client_id=config.get("client_id", "ipar4-line-simulator"),
        )
        self.client.on_connect = self._on_connect

        host = config["host"]
        port = int(config["port"])
        keepalive = int(config.get("keepalive_seconds", 30))
        timeout = float(config.get("connect_timeout_seconds", 8))

        try:
            self.client.connect(host, port, keepalive)
        except OSError as exc:
            raise ConnectionError(
                "Nem érhető el az MQTT-broker {}:{} címen. "
                "Indítsd el a helyi Mosquitto brokert, vagy kapcsold ki az "
                "MQTT-t a config.json fájlban.".format(host, port)
            ) from exc

        self.client.loop_start()
        if not self._connected.wait(timeout):
            self.client.disconnect()
            self.client.loop_stop()
            raise TimeoutError("Az MQTT-broker nem válaszolt időben.")
        if self._connection_error:
            self.client.disconnect()
            self.client.loop_stop()
            raise ConnectionError(
                "Az MQTT-broker elutasította a kapcsolatot: {}".format(
                    self._connection_error
                )
            )

    def _on_connect(self, client, userdata, connect_flags, reason_code, properties):
        if reason_code.is_failure:
            self._connection_error = str(reason_code)
        self._connected.set()

    def publish(self, event: Dict[str, Any]) -> None:
        """JSON esemény küldése a konfigurált MQTT-témára."""
        if self._closed:
            raise RuntimeError("Az MQTT-publisher már le van zárva.")

        payload = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        info = self.client.publish(self.topic, payload, qos=self.qos, retain=False)
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            raise ConnectionError(
                "Az MQTT-üzenet nem került küldési sorba (hibakód: {}).".format(
                    info.rc
                )
            )
        self._pending_messages.append(info)

    def close(self) -> None:
        """Megvárja, hogy a broker visszaigazolja a publikálásokat, majd bont."""
        if self._closed:
            return

        deadline = time.monotonic() + self.publish_timeout
        try:
            for info in self._pending_messages:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Lejárt az MQTT-küldésre szánt idő.")
                info.wait_for_publish(timeout=remaining)
                if not info.is_published():
                    raise TimeoutError("Egy MQTT-esemény nem igazolódott vissza.")
        finally:
            self.client.disconnect()
            self.client.loop_stop()
            self._closed = True
