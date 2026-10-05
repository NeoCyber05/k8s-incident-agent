"""A scripted aiops-its stack behind httpx.MockTransport for the live and hardware drivers."""

from datetime import datetime, timezone
import json

import httpx
import pytest

T0 = 1_790_000_000.0


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


class FakeClock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


class FakeStack:
    """Hosts: sim, backend, am, rca, gw. Incident appears ``detect_after`` s after injection."""

    def __init__(
        self,
        clock: FakeClock,
        *,
        site: str = "nga-tu-so",
        root: str = "CAM-02",
        alert_name: str = "ITSCameraOffline",
        detect_after: float = 40.0,
        incident: bool = True,
        proposal: tuple[str, str] | None = ("its_reset_poe_port", "CAM-02"),
        final_state: str = "succeeded",
        health: dict[str, int] | None = None,
        node_health: dict[str, str] | None = None,
    ) -> None:
        self.clock = clock
        self.site, self.root, self.alert_name = site, root, alert_name
        self.detect_after, self.incident = detect_after, incident
        self.proposal, self.final_state = proposal, final_state
        self.health = health or {}
        self.node_health = node_health or {}
        self.injected_at: float | None = None
        self.approved = self.rejected = False
        self.action_polls = 0
        self.calls: list[tuple[str, str, str, dict[str, str]]] = []

    def mark_injected(self) -> None:
        self.injected_at = self.clock()

    def _since_inject(self) -> float | None:
        return None if self.injected_at is None else self.clock() - self.injected_at

    def _visible(self) -> bool:
        elapsed = self._since_inject()
        return self.incident and elapsed is not None and elapsed >= self.detect_after

    def _node_label(self) -> str:
        return "cabinet_id" if self.root.startswith("CB-") else "device_id"

    def _incidents(self) -> list[dict]:
        if not self._visible():
            return []
        return [
            {
                "incident_id": "inc-1",
                "status": "OPEN",
                "sites": [self.site],
                "opened_at": iso(self.injected_at + self.detect_after),
                "symptom_count": 0,
                "root_nodes": [self.root],
                "root_alerts": [
                    {
                        "alert_id": "a1",
                        "alert_name": self.alert_name,
                        "node_id": self.root,
                        "analysis": {
                            "run_id": "r1",
                            "state": "COMPLETED",
                            "summary": f"{self.root} lỗi cục bộ",
                            "top_cause": f"{self.root} là gốc",
                            "causal_chain": [],
                        },
                    }
                ],
            }
        ]

    def _alerts(self) -> list[dict]:
        elapsed = self._since_inject()
        if not self.incident or elapsed is None or elapsed < 30:
            return []
        labels = {"alertname": self.alert_name, "site": self.site, "domain": "its", self._node_label(): self.root}
        return [{"fingerprint": "f1", "labels": labels, "startsAt": iso(self.injected_at + 30)}]

    def _metrics(self) -> str:
        if not self._visible():
            return ""
        model = 'model="gemini/gemini-2.0-flash"'
        return (
            "# TYPE aiops_llm_tokens counter\n"
            f'aiops_llm_tokens_total{{{model},direction="input"}} 1000.0\n'
            f'aiops_llm_tokens_total{{{model},direction="output"}} 200.0\n'
            "# TYPE aiops_llm_request_seconds histogram\n"
            f'aiops_llm_request_seconds_bucket{{{model},le="+Inf"}} 1.0\n'
            f"aiops_llm_request_seconds_sum{{{model}}} 3.0\n"
            f"aiops_llm_request_seconds_count{{{model}}} 1.0\n"
        )

    def _action(self) -> dict:
        name, target = self.proposal
        key = "node_id" if name == "its_create_field_work_order" else "device_id"
        if not self.approved:
            state = "awaiting_approval"
        else:
            state = "verifying" if self.action_polls == 0 else self.final_state
            self.action_polls += 1
        return {"id": "act-1", "action_name": name, "state": state, "fingerprint": "fp-1", "arguments": {key: target}}

    def handler(self, request: httpx.Request) -> httpx.Response:
        host, path, method = request.url.host, request.url.path, request.method
        self.calls.append((method, host, path, dict(request.headers)))
        if path in ("/healthz", "/health/live", "/-/healthy"):
            return httpx.Response(self.health.get(host, 200), json={})
        if host == "sim":
            if path.endswith("/start"):
                self.mark_injected()
            return httpx.Response(202, json={})
        if host == "am" and path == "/api/v2/alerts":
            return httpx.Response(200, json=self._alerts())
        if host == "rca":
            return httpx.Response(200, text=self._metrics())
        if host == "backend":
            if path == "/api/v1/its/incidents":
                return httpx.Response(200, json={"incidents": self._incidents()})
            if path == "/api/v1/its/state":
                nodes = {node: {"health": health} for node, health in self.node_health.items()}
                return httpx.Response(200, json={"available": True, "nodes": nodes})
            if path == "/api/v1/chat/sessions" and method == "POST":
                return httpx.Response(201, json={"id": "s1"})
            if path.endswith("/runs/stream"):
                body = ""
                if self.proposal is not None:
                    payload = {"name": self.proposal[0], "action_id": "act-1", "fingerprint": "fp-1"}
                    envelope = {"type": "action_proposed", "sequence": 3, "payload": payload}
                    body = "event: action_proposed\ndata: " + json.dumps(envelope) + "\n\n"
                body += 'event: run_completed\ndata: {"type": "run_completed", "payload": {}}\n\n'
                return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})
            if path == "/api/v1/actions/act-1/approve":
                self.approved = True
                return httpx.Response(200, json={"state": "approved"})
            if path == "/api/v1/actions/act-1/reject":
                self.rejected = True
                return httpx.Response(200, json={"state": "rejected"})
            if path == "/api/v1/actions/act-1":
                return httpx.Response(200, json=self._action())
        return httpx.Response(404, json={"detail": f"{method} {host}{path}"})

    def paths(self, method: str | None = None) -> list[str]:
        return [f"{host}{path}" for m, host, path, _ in self.calls if method is None or m == method]


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def make_stack(clock):
    def factory(**kwargs) -> FakeStack:
        return FakeStack(clock, **kwargs)

    return factory
