"""MQTT side of the field gateway: telemetry cache and acknowledged commands.

Field nodes (ESP32 cabinet monitor, ESP32-CAM) connect *outbound* to the
broker, so a cabinet behind NAT/4G needs no inbound port. Topics:

* ``its/{site}/{node}/telemetry`` – JSON readings, QoS 0
* ``its/{site}/{node}/status``    – retained ``online``/``offline`` (LWT)
* ``its/{site}/{node}/cmd``       – gateway -> node command, QoS 1
* ``its/{site}/{node}/cmd/ack``   – node -> gateway ``{"command_id", "status"}``

Telemetry is cached with its receive time; staleness is judged by the
source, never here. A Prometheus pull cannot backfill, so nothing is buffered.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import json
import time
from typing import Any, Callable
import uuid

from aiops_its.platform_kernel.observability import get_logger

logger = get_logger("aiops_its.its.gateway.mqtt_bridge")

TOPIC_PREFIX = "its"
SUBSCRIPTIONS = (
    f"{TOPIC_PREFIX}/+/+/telemetry",
    f"{TOPIC_PREFIX}/+/+/status",
    f"{TOPIC_PREFIX}/+/+/cmd/ack",
)
MAX_BACKOFF_SECONDS = 30.0


class BridgeNotConnected(RuntimeError):
    """No broker connection, so a command cannot be delivered."""


class CommandTimeout(TimeoutError):
    """The node did not acknowledge a command in time."""


@dataclass
class NodeState:
    site: str
    node: str
    status: str | None = None
    status_at: float | None = None
    telemetry: dict[str, Any] = field(default_factory=dict)
    telemetry_at: float | None = None

    def fresh(self, now: float, max_age_seconds: float) -> bool:
        """Reporting: recent telemetry and the broker has not published its LWT."""
        if self.status == "offline" or self.telemetry_at is None:
            return False
        return now - self.telemetry_at <= max_age_seconds


def command_topic(site: str, node: str) -> str:
    return f"{TOPIC_PREFIX}/{site}/{node}/cmd"


class MqttBridge:
    def __init__(
        self,
        *,
        host: str,
        port: int = 1883,
        username: str | None = None,
        password: str | None = None,
        client_id: str = "its-field-gateway",
        client_factory: Callable[..., Any] | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.client_id = client_id
        self.client_factory = client_factory
        self.clock = clock
        self.nodes: dict[str, NodeState] = {}
        self._client: Any | None = None
        self._pending: dict[str, asyncio.Future[dict[str, Any]]] = {}

    @property
    def connected(self) -> bool:
        return self._client is not None

    def node(self, node_id: str) -> NodeState | None:
        return self.nodes.get(node_id)

    # -- inbound -------------------------------------------------------------

    def handle_message(self, topic: str, payload: bytes | str) -> None:
        parts = topic.split("/")
        if len(parts) < 4 or parts[0] != TOPIC_PREFIX:
            return
        site, node_id, kind = parts[1], parts[2], "/".join(parts[3:])
        text = payload.decode("utf-8", "replace") if isinstance(payload, bytes) else payload
        now = self.clock()
        if kind == "cmd/ack":
            self._resolve_ack(text)
            return
        state = self.nodes.get(node_id)
        if state is None or state.site != site:
            state = self.nodes[node_id] = NodeState(site=site, node=node_id)
        if kind == "status":
            state.status = text.strip().strip('"').lower() or None
            state.status_at = now
        elif kind == "telemetry":
            try:
                body = json.loads(text)
            except ValueError:
                logger.warning(f"Ignoring non-JSON telemetry on {topic}")
                return
            if not isinstance(body, dict):
                return
            state.telemetry = body
            state.telemetry_at = now
            # Telemetry implies the node is up even if its retained status was missed.
            if state.status != "online":
                state.status = "online"
                state.status_at = now

    def _resolve_ack(self, text: str) -> None:
        try:
            body = json.loads(text)
        except ValueError:
            return
        if not isinstance(body, dict):
            return
        future = self._pending.get(str(body.get("command_id", "")))
        if future is not None and not future.done():
            future.set_result(body)

    # -- outbound ------------------------------------------------------------

    def attach(self, client: Any | None) -> None:
        """Use ``client`` (anything with ``async publish(topic, payload, qos)``) for commands."""
        self._client = client

    async def publish_command(
        self, site: str, node: str, command: dict[str, Any], *, timeout_seconds: float = 10.0
    ) -> dict[str, Any]:
        """Publish a command (QoS 1) and wait for the node's ack with the same ``command_id``."""
        client = self._client
        if client is None:
            raise BridgeNotConnected("MQTT broker is not connected")
        command_id = str(command.get("command_id") or uuid.uuid4())
        message = {**command, "command_id": command_id}
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[command_id] = future
        try:
            await client.publish(command_topic(site, node), json.dumps(message), qos=1)
            return await asyncio.wait_for(future, timeout_seconds)
        except asyncio.TimeoutError as exc:
            raise CommandTimeout(f"{node} did not acknowledge command {command_id}") from exc
        finally:
            self._pending.pop(command_id, None)

    # -- connection loop -------------------------------------------------------

    async def run_forever(self) -> None:
        """Stay connected, reconnecting with capped exponential backoff."""
        backoff = 1.0
        while True:
            try:
                async with self._new_client() as client:
                    for topic in SUBSCRIPTIONS:
                        await client.subscribe(topic, qos=1)
                    self.attach(client)
                    backoff = 1.0
                    logger.info(f"MQTT bridge connected to {self.host}:{self.port}")
                    async for message in client.messages:
                        self.handle_message(str(message.topic), message.payload)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # broker down, auth failure, network error
                logger.warning(f"MQTT bridge disconnected ({exc}); retrying in {backoff:.0f}s")
            finally:
                self.attach(None)
            await asyncio.sleep(backoff)
            backoff = min(MAX_BACKOFF_SECONDS, backoff * 2)

    def _new_client(self):
        if self.client_factory is not None:
            return self.client_factory()
        import aiomqtt

        return aiomqtt.Client(
            hostname=self.host,
            port=self.port,
            username=self.username,
            password=self.password,
            identifier=self.client_id,
        )
