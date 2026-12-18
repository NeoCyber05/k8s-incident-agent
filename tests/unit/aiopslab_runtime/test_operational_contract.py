from pathlib import Path

import yaml


REPO_ROOT = Path(__file__).resolve().parents[3]


def test_runtime_image_declares_dependencies_used_during_import() -> None:
    dockerfile = (REPO_ROOT / "infra" / "local" / "Dockerfile.aiopslab-runtime").read_text()

    dockerfile_lower = dockerfile.lower()
    assert "sqlalchemy" in dockerfile_lower
    assert "asyncpg" in dockerfile_lower
    assert "kubernetes" in dockerfile_lower
    assert "rich" in dockerfile_lower


def test_kind_config_pins_the_supported_kubernetes_node_image() -> None:
    kind_config = (REPO_ROOT / "AIOpsLab" / "kind" / "kind-config-windows.yaml").read_text()

    assert "image: kindest/node:v1.32.0" in kind_config


def test_prometheus_scrape_timeout_does_not_exceed_interval() -> None:
    values = yaml.safe_load(
        (REPO_ROOT / "infra" / "aiopslab" / "observation" / "prometheus-values.yaml").read_text()
    )
    global_config = values["server"]["global"]

    scrape_interval = int(global_config["scrape_interval"].removesuffix("s"))
    scrape_timeout = int(global_config["scrape_timeout"].removesuffix("s"))

    assert scrape_timeout <= scrape_interval


def test_observation_installer_skips_istio_manifest_without_crd() -> None:
    installer = (REPO_ROOT / "scripts" / "install-aiopslab-observation.ps1").read_text()

    assert "telemetries.telemetry.istio.io" in installer
    assert "Skipping Istio telemetry" in installer


def test_startup_kubeconfig_preserves_kind_tls_server_identity() -> None:
    startup_script = (REPO_ROOT / "scripts" / "start-k8s-incident-agent.ps1").read_text()

    assert "tls-server-name: 127.0.0.1" in startup_script


def test_hotel_gateway_selects_the_kompose_frontend_pod() -> None:
    manifests = list(yaml.safe_load_all(
        (REPO_ROOT / "infra" / "aiopslab" / "observation" / "gateway-services.yaml").read_text()
    ))
    hotel_gateway = next(item for item in manifests if item["metadata"]["name"] == "hotel-frontend-gateway")

    assert hotel_gateway["spec"]["selector"] == {"io.kompose.service": "frontend"}
