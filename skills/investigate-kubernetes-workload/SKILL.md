---
name: investigate-kubernetes-workload
description: >
  Inspect Kubernetes workloads, events, and service endpoints for restarts,
  crash loops, and missing pods. Use when the operator mentions pods,
  deployments, StatefulSets, events, or Kubernetes services.
---

# Investigate Kubernetes workload

## Order

1. `inspect_kubernetes_workloads` for the named workload/namespace. Record replica counts, ready/unavailable, and restart counts.
2. `inspect_kubernetes_events` in the same namespace. Prefer Warning events around the first restart, not the latest flood.
3. `inspect_kubernetes_service` when the operator asks why traffic fails or a Service has no endpoints.

## Fallback

- Unknown namespace ⇒ ask only if the tool result cannot list candidates; otherwise pick the namespace the tool returned.
- Empty events with unhealthy replicas ⇒ say events were empty; do not invent CrashLoopBackOff.
- This playbook does not restart, scale, or delete anything. Scaling requires `propose-workload-mitigation` and operator approval.
