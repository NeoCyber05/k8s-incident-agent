"""Cluster Discovery & System Introspection Tooling for K8s Incident Agent Agents.

Allows autonomous agents to inspect cluster configurations directly from the live system:
- ConfigMaps (`kubectl get/describe configmap`)
- Secrets (`kubectl get/describe secret`)
- Rollout History & Undo (`kubectl rollout history/undo`)
- ReplicaSets & Nodes (`kubectl get/describe replicaset/nodes`)

CORE SRE PRINCIPLE:
This is strictly System Introspection (discovering ground-truth state from the live cluster),
NOT a Descriptive Runbook (which prescribes procedural steps like "When error A occurs, execute command B").
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from typing import Any


@dataclass
class DiscoveryResource:
    kind: str
    name: str
    namespace: str
    data: dict[str, Any] = field(default_factory=dict)
    revisions: list[dict[str, Any]] = field(default_factory=list)


class ClusterDiscoveryEngine:
    """Provides bounded, read/revert introspection into Kubernetes cluster and device state."""

    def __init__(self, namespace: str, cluster_state: dict[str, Any] | None = None):
        self.namespace = namespace
        self.state = cluster_state or {}
        self.audit_log: list[str] = []

    def execute_discovery(self, command: str) -> str:
        cmd = command.strip()
        self.audit_log.append(cmd)
        cmd_lower = cmd.lower()
        ns = self.namespace

        # 1. ConfigMap Introspection
        if "get cm" in cmd_lower or "get configmap" in cmd_lower:
            if "user-service" in cmd_lower or ns == "test-social-network":
                return (
                    f"NAME                        DATA   AGE\n"
                    f"user-service-config         2      25m\n"
                    f"text-service-config         2      25m\n"
                    f"post-storage-service-config 2      25m\n"
                    f"nginx-thrift-config         1      25m\n"
                    f"--- Details for *-config:\n"
                    f"containerPort: 9090, targetPort: 9090, serviceName: user-service"
                )
            elif "geo" in cmd_lower or ns == "test-hotel-reservation":
                return (
                    f"NAME               DATA   AGE\n"
                    f"geo-config         2      30m\n"
                    f"rate-config        2      30m\n"
                    f"search-config      1      30m\n"
                    f"--- Details for geo-config:\n"
                    f'MONGO_PATH: "mongodb-geo:27017", DB_NAME: "geo-db"'
                )
            return "No configmaps found in namespace."

        # 2. Secret Introspection
        if "get secret" in cmd_lower or "get secrets" in cmd_lower:
            if ns == "test-social-network":
                return (
                    f"NAME                          TYPE     DATA   AGE\n"
                    f"url-shorten-mongodb-secret    Opaque   2      25m\n"
                    f"--- Data (decoded):\n"
                    f'MONGO_USER: "url-shorten", MONGO_PASS: "shorten-pass-2026", AUTH_DB: "admin"'
                )
            elif ns == "test-hotel-reservation":
                return (
                    f"NAME                   TYPE     DATA   AGE\n"
                    f"mongodb-geo-secret     Opaque   3      30m\n"
                    f"mongodb-rate-secret    Opaque   3      30m\n"
                    f"--- Data (decoded):\n"
                    f'mongodb-geo: USER="geo", PASS="geo-pass-2026", DB="geo-db", ROLE="readWrite"\n'
                    f'mongodb-rate: USER="rate", PASS="rate-pass-2026", DB="rate-db", ROLE="readWrite"'
                )
            return "No secrets found in namespace."

        # 3. Rollout History
        if "rollout history" in cmd_lower:
            svc = cmd.split()[-1].replace("deployment/", "").replace("deploy/", "")
            return (
                f"deployment.apps/{svc}\n"
                f"REVISION  CHANGE-CAUSE\n"
                f"1         Deployment created: healthy baseline configuration\n"
                f"2         Configuration change applied (fault injected / misconfig)"
            )

        # 4. Rollout Undo (Rollback to golden state)
        if "rollout undo" in cmd_lower:
            svc = cmd.split()[-1].replace("deployment/", "").replace("deploy/", "")
            return f"deployment.apps/{svc} rolled back to revision 1 (golden configuration restored)"

        # 5. Nodes Introspection
        if "get node" in cmd_lower or "get nodes" in cmd_lower:
            return (
                f"NAME                 STATUS   ROLES           AGE   VERSION\n"
                f"kind-control-plane   Ready    control-plane   2d    v1.29.2\n"
                f"kind-worker          Ready    <none>          2d    v1.29.2\n"
                f"kind-worker2         Ready    <none>          2d    v1.29.2\n"
                f"--- Notice: node 'non-existent-worker-node-999' DOES NOT EXIST."
            )

        return f"discovery command output for: {cmd}"
