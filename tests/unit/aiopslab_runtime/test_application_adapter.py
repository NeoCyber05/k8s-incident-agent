import pytest
from pathlib import Path
from k8s_incident_agent.lab.application_catalog import ApplicationCatalog
from k8s_incident_agent.aiopslab_runtime.application_adapter import KubernetesApplicationAdapter


REPO_ROOT = Path(__file__).resolve().parents[3]
APPLICATIONS_PATH = REPO_ROOT / "config" / "lab" / "applications"
TELEMETRY_SOURCES_PATH = REPO_ROOT / "config" / "lab" / "telemetry_sources.yaml"


class MockKubeCtl:
    def __init__(self, pods_json: str):
        self.pods_json = pods_json
        self.commands = []

    def exec_command(self, cmd: str) -> str:
        self.commands.append(cmd)
        if "get pods" in cmd:
            return self.pods_json
        return ""


class MockApp:
    def __init__(self):
        self.prereqs_called = False
        self.deploy_called = False

    def ensure_prerequisites(self):
        self.prereqs_called = True

    def deploy(self):
        self.deploy_called = True


@pytest.fixture
def catalog():
    return ApplicationCatalog.from_directory(APPLICATIONS_PATH, TELEMETRY_SOURCES_PATH)


@pytest.mark.asyncio
async def test_adapter_observe_ready_pods(catalog):
    spec = catalog.get("hotel-reservation")
    # Generate pods json where all required workloads have a ready pod
    pod_items = []
    for w in spec.health.required_workloads:
        pod_items.append({
            "metadata": {"name": f"{w}-12345-abcde"},
            "status": {
                "phase": "Running",
                "conditions": [{"type": "Ready", "status": "True"}],
            },
        })
    import json
    pods_json = json.dumps({"items": pod_items})

    kubectl = MockKubeCtl(pods_json)
    adapter = KubernetesApplicationAdapter(kubectl=kubectl)
    obs = await adapter.observe(spec)

    assert obs.is_ready is True
    assert all(w.ready for w in obs.workloads)
    assert all(e.ready for e in obs.endpoints)


@pytest.mark.asyncio
async def test_adapter_accepts_ready_pods_with_historical_error_state(catalog):
    spec = catalog.get("hotel-reservation")
    import json

    pod_items = []
    for workload in spec.health.required_workloads:
        pod_items.append({
            "metadata": {"name": f"{workload}-12345-abcde"},
            "status": {
                "phase": "Running",
                "conditions": [{"type": "Ready", "status": "True"}],
                "containerStatuses": [{
                    "ready": True,
                    "lastState": {"terminated": {"reason": "Error"}},
                }],
            },
        })

    adapter = KubernetesApplicationAdapter(kubectl=MockKubeCtl(json.dumps({"items": pod_items})))
    observation = await adapter.observe(spec)

    assert observation.is_ready is True
    assert observation.reason_code is None


@pytest.mark.asyncio
async def test_adapter_observe_unready_pods(catalog):
    spec = catalog.get("hotel-reservation")
    import json
    pods_json = json.dumps({"items": []})  # no pods

    kubectl = MockKubeCtl(pods_json)
    adapter = KubernetesApplicationAdapter(kubectl=kubectl)
    obs = await adapter.observe(spec)

    assert obs.is_ready is False
    assert obs.reason_code == "WORKLOADS_UNREADY"


@pytest.mark.asyncio
async def test_adapter_observe_kubectl_error(catalog):
    spec = catalog.get("hotel-reservation")
    kubectl = MockKubeCtl("Error from server (NotFound): namespaces not found")
    adapter = KubernetesApplicationAdapter(kubectl=kubectl)
    obs = await adapter.observe(spec)

    assert obs.is_ready is False
    assert obs.reason_code == "KUBERNETES_UNAVAILABLE"


@pytest.mark.asyncio
async def test_adapter_reconcile_calls_prereqs_and_deploy(catalog, monkeypatch):
    spec = catalog.get("hotel-reservation")
    import json
    pods_json = json.dumps({"items": []})
    kubectl = MockKubeCtl(pods_json)
    mock_app = MockApp()

    adapter = KubernetesApplicationAdapter(
        apps={"hotel-reservation": mock_app},
        kubectl=kubectl,
    )
    obs = await adapter.observe(spec)
    assert obs.is_ready is False

    commands = []
    monkeypatch.setattr("k8s_incident_agent.aiopslab_runtime.application_adapter.subprocess.run", lambda command, **kwargs: commands.append(command))
    await adapter.reconcile(spec, obs)
    assert mock_app.prereqs_called is True
    assert mock_app.deploy_called is True
    assert commands[0][:3] == ["kubectl", "apply", "-k"]
    assert commands[1][:4] == ["kubectl", "patch", "service", "jaeger"]
    patch = json.loads(commands[1][-1])
    assert patch[0]["value"] == {"app": "tempo-collector"}
    assert {p["port"] for p in patch[1]["value"]} == {6831, 6832, 14268, 14250}
    assert commands[2][-1] == "--timeout=60s"
    assert commands[3] == ["kubectl", "delete", "deployment", "jaeger", "-n", spec.namespace, "--ignore-not-found"]


def test_trace_restore_does_not_remove_previous_backend_when_collector_fails(catalog, monkeypatch):
    import subprocess
    commands = []

    def fail_rollout(command, **kwargs):
        commands.append(command)
        if command[1] == "rollout":
            raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr("k8s_incident_agent.aiopslab_runtime.application_adapter.subprocess.run", fail_rollout)
    with pytest.raises(subprocess.CalledProcessError):
        KubernetesApplicationAdapter()._restore_trace_receiver(catalog.get("hotel-reservation"))
    assert len(commands) == 3
