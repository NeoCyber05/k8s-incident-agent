---
name: propose-workload-mitigation
description: >
  Propose a typed workload change such as scaling replicas. Use when the
  operator asks to scale, restart via an approved action, or mitigate an
  already-observed saturation or replica problem. This only creates an
  approval request.
---

# Propose workload mitigation

This playbook never executes a change.

1. Ground the target first (workload, namespace, current replicas or error) with a read tool. If you have no observation, do not propose.
2. Call the matching proposal tool (usually `scale_workload`) with cluster, namespace, workload, replicas, and a concrete reason.
3. The tool creates an approval request. Tell the operator to review fingerprint, blast radius, and approve or reject in the action card.
4. After proposing, stop. Do not claim the workload already changed. Do not retry the same proposal in this turn.

If the operator has not asked to change anything, do not load or follow this playbook.
