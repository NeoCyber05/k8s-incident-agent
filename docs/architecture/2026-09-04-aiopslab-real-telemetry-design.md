# AIOpsLAB Real-Telemetry Benchmark Design

**Date:** 2026-09-04  
**Status:** Proposed for implementation review  
**Scope:** VietOps integration with the Hotel Reservation and Social Network applications bundled through AIOpsLab

## 1. Objective

Replace fixture-driven AIOpsLAB runs with production-like, end-to-end benchmark runs. A run must deploy or select a real application, establish a healthy baseline, generate real workload, inject a real fault, let the observability pipeline detect the resulting signals, create an alert through Prometheus and Alertmanager, run RCA from live evidence, recover the fault, and verify recovery.

The design must also make Prometheus integration application-driven. Adding an application must require configuration and an adapter only when its lifecycle differs, rather than hard-coded dashboard or backend changes.

## 2. Current State and Gaps

The VietOps lab catalogue currently describes Hotel Reservation and Social Network scenarios as `fixture` runs. `LabRunner` pushes synthesized logs to Loki, creates an Alertmanager-shaped payload directly, and provides fixture metrics to RCA. Those metric values never enter Prometheus, so dashboard charts do not react to benchmark runs.

AIOpsLab already contains the real lifecycle building blocks:

- application deployment into Kubernetes namespaces;
- `wrk2` workload generation;
- application, Kubernetes, and Chaos Mesh fault injection;
- explicit fault recovery;
- an in-cluster Prometheus installation and APIs for querying Kubernetes, container, and Istio metrics.

Hotel Reservation uses namespace `test-hotel-reservation`. Social Network uses namespace `test-social-network`. Their actual Helm charts and workload scripts reside in the `aiopslab-applications` Git submodule, which must be populated before runtime verification.

## 3. Design Principles

1. **Observe consequences, do not manufacture evidence.** Telemetry-mode runs must never create their own incident alert or inject expected evidence into RCA.
2. **Application-driven configuration.** Application identity, namespaces, service aliases, telemetry queries, alert rules, and supported scenarios are catalogue data.
3. **One real signal path.** Metrics flow through Prometheus and Alertmanager. Logs flow through the configured log collector and Loki. RCA consumes those same stores.
4. **Explicit lifecycle and cleanup.** Every mutation has a compensating recovery action, including failure and cancellation paths.
5. **No leaked ground truth.** Expected service and fault information remain evaluation-only and are not exposed to RCA prompts or public run DTOs.
6. **Bounded labels.** Application, service, environment, namespace, and scenario type are bounded labels. Run IDs stay in business/audit state and log fields, not broadly on metric series.

## 4. Target Architecture

```text
AIOpsLAB UI
    |
    v
VietOps Lab API -----> Lab Run Store (PostgreSQL)
    |
    v
AIOpsLab Runtime Adapter
    |-- deploy/select application
    |-- verify healthy baseline
    |-- start wrk2 workload
    |-- inject configured fault
    |-- recover fault on completion/failure/cancel
    v
Kubernetes application namespaces
    |                    |
    | metrics            | logs
    v                    v
Prometheus <--------- Kubernetes discovery     Loki
    |
    | recording/alert rules
    v
Alertmanager --> VietOps alert ingestion --> RCA worker
                                             |       |
                                             v       v
                                         Prometheus  Loki
```

The AIOpsLab Runtime Adapter owns benchmark orchestration only. It does not create alerts, synthesize telemetry, or provide ground truth to RCA.

## 5. Application Integration Catalogue

Create application definitions under `config/lab/applications/`. A definition describes how an application is discovered and interpreted, while scenario definitions continue to describe which workload and fault to run.

Example:

```yaml
application_id: hotel-reservation
display_name: Hotel Reservation
runtime: aiopslab_kubernetes
namespace: test-hotel-reservation
frontend:
  service: frontend
  port: 5000
discovery:
  type: kubernetes
  namespace_selector:
    match_names:
      - test-hotel-reservation
service_identity:
  workload_label_candidates:
    - app
    - app.kubernetes.io/name
    - destination_workload
signals:
  traffic: app:http_requests:rate1m
  errors: app:http_errors:ratio1m
  latency_p95: app:http_request_duration:p95
  saturation_cpu: app:container_cpu:ratio
log_profile: application_json
```

Required validation:

- unique `application_id`;
- syntactically valid Kubernetes namespace;
- known runtime adapter;
- all referenced recording rules exist;
- all scenario application/service references resolve;
- service selectors are bounded and cannot contain arbitrary PromQL;
- public models exclude expected root cause and evaluation answers.

The first two application packs are:

- `hotel-reservation.yaml` for `test-hotel-reservation`;
- `social-network.yaml` for `test-social-network`.

## 6. Prometheus Integration

### 6.1 Deployment model

Use the Prometheus deployed in the AIOpsLab Kubernetes cluster as the authoritative source for benchmark application telemetry. VietOps accesses it through a configured URL. Local Docker Prometheus remains available for VietOps infrastructure and the optional sample service, but it is not the source of truth for Kubernetes application benchmarks.

The configuration must support named telemetry sources:

```yaml
telemetry_sources:
  vietops-local:
    type: prometheus
    url: http://prometheus:9090
  aiopslab-cluster:
    type: prometheus
    url: http://prometheus-server.observe.svc.cluster.local
```

Each lab application references `aiopslab-cluster`. Dashboard and RCA queries resolve the source from application/run metadata rather than a single global URL.

### 6.2 Discovery

Prometheus uses Kubernetes service discovery across approved application namespaces. Relabeling attaches canonical labels:

- `application`;
- `service`;
- `namespace`;
- `environment`;
- `cluster`.

Initial telemetry relies on existing Kubernetes/container metrics and Istio metrics where available. Direct application `/metrics` endpoints can be added later without changing the catalogue contract.

### 6.3 Canonical recording rules

Dashboard and alerting query canonical recording rules rather than upstream application-specific metric names:

- `app:http_requests:rate1m`;
- `app:http_errors:ratio1m`;
- `app:http_request_duration:p95`;
- `app:container_cpu:ratio`;
- `app:container_memory:ratio`;
- `app:kube_available_replicas:count`;
- `app:kube_restarts:increase5m`.

Recording rules preserve `application`, `service`, `namespace`, `environment`, and `cluster`. This permits the same dashboard panels and generic alert templates to work for different applications.

### 6.4 Alerting

Alert rules use canonical recordings and emit the labels required by VietOps ingestion. Detection remains genuinely signal-based. A telemetry benchmark is invalid if it bypasses Alertmanager.

Rules may be generic or application-pack-specific. Each rule declares:

- signal and threshold;
- hold duration;
- applicable applications/services;
- severity and log type;
- stable runbook hint.

Benchmark correlation uses the active lab-run record plus application, namespace, scenario, and time window. It must not add high-cardinality run IDs to every metric series.

## 7. Benchmark Lifecycle

A run is asynchronous and persists its state:

```text
QUEUED
  -> PREPARING_APPLICATION
  -> VERIFYING_BASELINE
  -> STARTING_WORKLOAD
  -> INJECTING_FAULT
  -> OBSERVING
  -> ALERT_DETECTED
  -> RCA_RUNNING
  -> RECOVERING
  -> VERIFYING_RECOVERY
  -> COMPLETED
```

Terminal failure states are `FAILED`, `TIMED_OUT`, and `CANCELLED`. Each failure after fault injection transitions through `RECOVERING` before becoming terminal unless recovery itself fails. A separate `recovery_status` records `NOT_REQUIRED`, `SUCCEEDED`, or `FAILED`.

### 7.1 Baseline gate

Before injection, the runner must prove:

- the target namespace and expected services exist;
- required pods are ready;
- Prometheus has fresh series for the application;
- workload requests succeed at an acceptable baseline;
- no matching alert is already firing.

Failure of any gate stops the run without injecting a fault.

### 7.2 Workload and injection

The runtime adapter invokes AIOpsLab's existing workload and fault lifecycle for the selected problem. The scenario catalogue maps a public scenario ID to an AIOpsLab problem ID and runtime parameters. The runner records command/result provenance but not ground truth in the alert or RCA evidence.

### 7.3 Observation gate

The runner waits for externally produced evidence:

- Prometheus series change after injection;
- Alertmanager reports a matching firing alert;
- VietOps ingestion persists that alert;
- RCA is associated with the ingested alert.

Timeouts identify which boundary failed. The runner must not compensate for missing signals by creating an alert itself.

### 7.4 Recovery gate

The runner calls AIOpsLab fault recovery, stops the workload, then verifies:

- target pods/services are healthy;
- canonical signals return inside configured recovery thresholds;
- the alert resolves or becomes inactive within the timeout.

## 8. AIOpsLab Runtime Boundary

Do not import problem classes directly into the VietOps API process. Introduce a small AIOpsLab runtime service API with lifecycle endpoints:

- `GET /problems`;
- `POST /runs`;
- `GET /runs/{run_id}`;
- `POST /runs/{run_id}/cancel`;
- `POST /runs/{run_id}/recover`.

The runtime service owns Kubernetes credentials and executes AIOpsLab operations. VietOps stores its own run state and polls the runtime status. This isolates AIOpsLab dependencies and prevents blocking Kubernetes/workload operations from running inside the main API process.

Only one mutating run may target the same application namespace at a time. PostgreSQL locking or a runtime lease enforces this constraint.

## 9. Dashboard and AIOpsLAB UI

The dashboard becomes application-aware:

- telemetry source selector when more than one source exists;
- application and service filters populated from the catalogue and observed labels;
- Golden Signals scoped to the selected application;
- deployment/pod health panels from Kubernetes metrics;
- clear baseline, fault, alert, RCA, and recovery markers on time-series charts.

The AIOpsLAB run page shows the persisted lifecycle rather than a single “accepted” receipt. It links to a dashboard view pre-filtered by application, namespace, source, and run time window.

Fixture runs, if retained for automated tests, are labeled `Offline fixture` and cannot be presented as real telemetry simulations.

`sample-service` moves to an optional Docker Compose profile. It remains useful for local smoke tests but is not counted as an AIOpsLab target application.

## 10. Error Handling and Safety

- Refuse injection if baseline telemetry is absent or stale.
- Record typed failures for runtime unavailable, deployment failure, workload failure, injection failure, Prometheus unavailable, alert timeout, RCA timeout, and recovery failure.
- Always attempt recovery after successful or partially successful injection.
- Make recovery idempotent.
- Persist lifecycle transitions and timestamps for auditability.
- Redact Kubernetes secrets, connection strings, and environment variable values from logs and API responses.
- Limit mutation to the configured namespace and allow-listed AIOpsLab problem IDs.
- Prevent simultaneous scenarios from mutating the same namespace.

## 11. Testing and Verification

### 11.1 Static and unit tests

- catalogue validation and duplicate detection;
- application/scenario reference resolution;
- telemetry source routing;
- canonical query construction and label safety;
- lifecycle transitions, timeouts, cancellation, and idempotent recovery;
- ground-truth exclusion from public DTOs, alerts, prompts, and evidence;
- runtime adapter contract tests.

### 11.2 Component tests

- fake AIOpsLab runtime plus fake Prometheus/Alertmanager verifies the full state machine;
- Prometheus rule tests validate canonical recordings and alert thresholds;
- dashboard tests verify application/source filtering and run markers;
- existing non-benchmark alert ingestion and RCA behavior remains unchanged.

### 11.3 Real end-to-end acceptance

For both Hotel Reservation and Social Network, verify one real scenario:

1. deploy application and reach healthy baseline;
2. observe baseline metrics in Prometheus and the VietOps dashboard;
3. generate workload and inject the configured fault;
4. observe a visible signal change;
5. receive the alert through Alertmanager, without direct lab ingestion;
6. complete RCA using only live Prometheus/Loki evidence;
7. recover the fault;
8. observe application health and signals return to normal;
9. verify no ground truth appeared in evidence or agent input.

Tests that use mocks or fixtures do not satisfy this end-to-end acceptance criterion.

## 12. Delivery Boundaries

Implementation should be split into independently verifiable increments:

1. catalogue and named telemetry-source model;
2. canonical recording/alert rules and application-aware dashboard queries;
3. isolated AIOpsLab runtime lifecycle API;
4. asynchronous VietOps lab-run state machine and recovery guarantees;
5. Hotel Reservation integration pack and real E2E run;
6. Social Network integration pack and real E2E run;
7. optional sample-service Compose profile and fixture-mode UI clarification.

The first real E2E run requires initializing the `AIOpsLab/aiopslab-applications` submodule and access to a Kubernetes cluster with the required AIOpsLab dependencies, including the observability stack and the fault injector used by the selected scenario.

## 13. Out of Scope

- production high availability or disaster recovery for Prometheus;
- multi-tenant authorization beyond the current local-first environment;
- rewriting upstream Hotel Reservation or Social Network services solely to expose new metrics;
- using expected root cause as RCA evidence;
- claiming real E2E completion from fixture, mocked, or component-only tests.
