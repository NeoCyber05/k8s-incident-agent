"""Kubernetes backed executors for the telemetry scenarios exposed in the lab."""

from __future__ import annotations

from pathlib import Path
import time

from k8s_incident_agent.aiopslab_runtime.experiment import WorkloadReceipt


SOCIAL_TARGET_PORT_PROBLEM = "k8s_target_port-misconfig-detection-1"
HOTEL_GEO_MISCONFIG_PROBLEM = "misconfig_app_hotel_res-detection-1"


class SocialTargetPortExecutor:
    namespace = "test-social-network"
    service = "user-service"
    healthy_port = 9090
    faulty_port = 9999
    script_relative_path = "socialNetwork/wrk2/scripts/social-network/compose-post.lua"
    script_filename = "compose-post.lua"
    workload_url = "http://nginx-thrift:8080/wrk2-api/post/compose"

    def __init__(self) -> None:
        from kubernetes import client, config

        config.load_kube_config()
        self.k8s = client
        self.core = self.k8s.CoreV1Api()
        self.batch = self.k8s.BatchV1Api()

    @staticmethod
    def _names(run_id: str) -> tuple[str, str]:
        suffix = run_id.replace("-", "")[:12]
        return f"aiops-workload-{suffix}", f"aiops-script-{suffix}"

    def verify_baseline(self, expected_generation: str | None = None) -> None:
        service = self.core.read_namespaced_service(self.service, self.namespace)
        if service.spec.ports[0].target_port != self.healthy_port:
            raise RuntimeError("user-service targetPort is not at its healthy baseline")

    def start_workload(self, lab_run_id: str) -> WorkloadReceipt:
        job_name, config_name = self._names(lab_run_id)
        script_path = (
            Path(__file__).resolve().parents[4]
            / "AIOpsLab/aiopslab-applications"
            / self.script_relative_path
        )
        script = script_path.read_text(encoding="utf-8")
        self.core.create_namespaced_config_map(
            self.namespace,
            self.k8s.V1ConfigMap(metadata=self.k8s.V1ObjectMeta(name=config_name), data={self.script_filename: script}),
        )
        container = self.k8s.V1Container(
            name="wrk2",
            image="deathstarbench/wrk2-client:latest",
            image_pull_policy="IfNotPresent",
            args=[
                "wrk", "-D", "exp", "-t", "2", "-c", "2", "-d", "900s", "-L",
                "-s", f"/scripts/{self.script_filename}",
                self.workload_url, "-R", "20", "--latency",
            ],
            volume_mounts=[self.k8s.V1VolumeMount(name="script", mount_path="/scripts", read_only=True)],
        )
        pod = self.k8s.V1PodTemplateSpec(
            metadata=self.k8s.V1ObjectMeta(annotations={"sidecar.istio.io/inject": "false"}),
            spec=self.k8s.V1PodSpec(
                restart_policy="Never",
                containers=[container],
                volumes=[self.k8s.V1Volume(name="script", config_map=self.k8s.V1ConfigMapVolumeSource(name=config_name))],
            ),
        )
        self.batch.create_namespaced_job(
            self.namespace,
            self.k8s.V1Job(metadata=self.k8s.V1ObjectMeta(name=job_name), spec=self.k8s.V1JobSpec(template=pod, backoff_limit=0)),
        )
        for _ in range(30):
            pods = self.core.list_namespaced_pod(self.namespace, label_selector=f"job-name={job_name}").items
            if pods and pods[0].status.phase == "Running":
                return WorkloadReceipt(name=job_name, owner_run_id=lab_run_id)
            if pods and pods[0].status.phase == "Failed":
                raise RuntimeError(f"Workload {job_name} failed before fault injection")
            time.sleep(1)
        raise RuntimeError(f"Workload {job_name} did not start within 30 seconds")

    def inject_fault(self, lab_run_id: str) -> None:
        self._set_target_port(self.healthy_port, self.faulty_port)

    def recover(self, lab_run_id: str):
        from kubernetes.client.exceptions import ApiException

        self._restore_fault()
        job_name, config_name = self._names(lab_run_id)
        try:
            self.batch.delete_namespaced_job(job_name, self.namespace, propagation_policy="Background")
        except ApiException as exc:
            if exc.status != 404:
                raise
        try:
            self.core.delete_namespaced_config_map(config_name, self.namespace)
        except ApiException as exc:
            if exc.status != 404:
                raise

    def _restore_fault(self) -> None:
        self._set_target_port(self.faulty_port, self.healthy_port)

    def _set_target_port(self, expected: int, target: int) -> None:
        service = self.core.read_namespaced_service(self.service, self.namespace)
        port = service.spec.ports[0]
        if port.target_port == target:
            return
        if port.target_port != expected:
            raise RuntimeError(f"Unexpected user-service targetPort: {port.target_port}")
        self.core.patch_namespaced_service(
            self.service,
            self.namespace,
            {"spec": {"ports": [{"name": port.name, "port": port.port, "protocol": port.protocol, "targetPort": target}]}},
        )
        changed = self.core.read_namespaced_service(self.service, self.namespace)
        if changed.spec.ports[0].target_port != target:
            raise RuntimeError("Service targetPort patch was not confirmed")


class HotelGeoMisconfigExecutor(SocialTargetPortExecutor):
    namespace = "test-hotel-reservation"
    service = "geo"
    healthy_image = "yinfangchen/hotelreservation:latest"
    faulty_image = "yinfangchen/geo:app3"
    script_relative_path = "hotelReservation/wrk2/scripts/hotel-reservation/mixed-workload_type_1.lua"
    script_filename = "mixed-workload_type_1.lua"
    workload_url = "http://frontend:5000"

    def __init__(self) -> None:
        super().__init__()
        self.apps = self.k8s.AppsV1Api()

    def verify_baseline(self, expected_generation: str | None = None) -> None:
        deployment = self.apps.read_namespaced_deployment(self.service, self.namespace)
        if deployment.spec.template.spec.containers[0].image != self.healthy_image:
            raise RuntimeError("geo deployment is not at its healthy image baseline")

    def inject_fault(self, lab_run_id: str) -> None:
        self._set_geo_image(self.healthy_image, self.faulty_image)

    def _restore_fault(self) -> None:
        self._set_geo_image(self.faulty_image, self.healthy_image)

    def _set_geo_image(self, expected: str, target: str) -> None:
        deployment = self.apps.read_namespaced_deployment(self.service, self.namespace)
        container = deployment.spec.template.spec.containers[0]
        if container.image == target:
            return
        if container.image != expected:
            raise RuntimeError(f"Unexpected geo image: {container.image}")
        self.apps.patch_namespaced_deployment(
            self.service,
            self.namespace,
            {"spec": {"template": {"spec": {"containers": [{"name": container.name, "image": target}]}}}},
        )
        changed = self.apps.read_namespaced_deployment(self.service, self.namespace)
        if changed.spec.template.spec.containers[0].image != target:
            raise RuntimeError("Geo deployment image patch was not confirmed")


def live_executor_factory(problem_id: str):
    if problem_id == SOCIAL_TARGET_PORT_PROBLEM:
        return SocialTargetPortExecutor()
    if problem_id == HOTEL_GEO_MISCONFIG_PROBLEM:
        return HotelGeoMisconfigExecutor()
    raise ValueError(f"No live executor is configured for problem {problem_id}")
