---
name: triage-service-degradation
description: >
  Correlate firing alerts with Prometheus, Loki, and traces for a degrading
  service. Use when the operator asks about latency, errors, saturation,
  baseline drift, or an active alert on a named service.
---

# Triage service degradation

Load this playbook before guessing a single datasource. Do not treat this text as evidence.

## Order

1. `inspect_active_alerts` for the named service (or the whole environment if the service is unknown). If the tool is empty, continue; empty is not a root cause.
2. `query_prometheus_metric` with the tightest matching template (`http_requests_5xx_rate`, `container_cpu_usage`, `container_memory_usage`, latency templates). Compare against the same window the operator named; default 15 minutes.
3. If metrics are empty, error, or only show a downstream symptom, `query_loki_logs` for the same service and window. Look for the first ERROR/panic before the metric inflection, not the noisiest line.
4. If the question mentions traces, Jaeger, or a slow request path, `query_traces` after metrics/logs have a candidate, not before.

## Fallback

- Empty result ⇒ say the source returned no data and try the next source. Do not invent values.
- Tool error ⇒ report the limitation and continue with remaining sources.
- After one pass, stop repeating the same template. Change template, service, or window once; then answer with what you have.

## Answer

Cite tool observations only. Never claim a mutation happened. If mitigation is requested, load `propose-workload-mitigation` instead of executing a change.
