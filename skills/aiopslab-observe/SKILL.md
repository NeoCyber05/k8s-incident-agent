---
name: aiopslab-observe
description: >
  Observe an advertised AIOpsLab application through logs, metrics, or traces.
  Use when the session is an AIOpsLab problem and the next step is to inspect
  advertised telemetry rather than mutate the application.
---

# AIOpsLab observe

Reserved for the benchmark adapter. Prefer a read action that is actually advertised (`get_logs`, `get_metrics`, or `get_traces`). Empty observations are not a diagnosis. Never emit `exec_shell` from this playbook.
