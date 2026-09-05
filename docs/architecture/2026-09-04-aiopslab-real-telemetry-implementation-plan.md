# AIOpsLAB Real-Telemetry Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run Hotel Reservation and Social Network benchmarks through real Kubernetes workload, fault, Prometheus, Alertmanager, Loki, RCA, and recovery paths while making telemetry integration configuration-driven.

**Architecture:** Add validated application and telemetry-source catalogues, route dashboard/RCA Prometheus access by source, and isolate AIOpsLab Kubernetes mutations behind a runtime API. A persisted asynchronous lab-run state machine coordinates baseline, workload, fault, observation, RCA, and recovery without manufacturing alerts or evidence.

**Tech Stack:** Python 3.10+, FastAPI, Pydantic v2, SQLAlchemy/Alembic, httpx, Prometheus/PromQL, Kubernetes/AIOpsLab, React 18, TypeScript, TanStack Query, Vitest.

**Spec:** `docs/architecture/2026-09-04-aiopslab-real-telemetry-design.md`

## Global Constraints

- Do not stage, commit, push, create branches, or rewrite Git history.
- Runtime/application code remains under `src`; YAML configuration remains under `config`.
- Telemetry-mode runs cannot directly ingest Alertmanager-shaped alerts or use fixture evidence.
- Expected root cause remains evaluation-only and never appears in public DTOs, alert labels, prompts, or evidence.
- Metric labels are bounded; benchmark run IDs are not attached to broad metric series.
- Every injected fault must have idempotent recovery on success, failure, timeout, or cancellation.
- Mock/component checks do not count as real end-to-end evidence.

---

### Task 1: Validated Application and Telemetry-Source Catalogue

**Files:**
- Create: `src/backend/aiops_its/lab/application_catalog.py`
- Create: `config/lab/applications/hotel-reservation.yaml`
- Create: `config/lab/applications/social-network.yaml`
- Create: `config/lab/telemetry_sources.yaml`
- Modify: `src/backend/aiops_its/platform_kernel/config.py`
- Test: `tests/unit/lab/test_application_catalog.py`

**Interfaces:**
- Produces: `ApplicationCatalog.from_directory(path, telemetry_sources_path) -> ApplicationCatalog`
- Produces: `ApplicationCatalog.get(application_id) -> LabApplication`
- Produces: `ApplicationCatalog.list_applications() -> tuple[LabApplication, ...]`
- Produces: `TelemetrySourceCatalog.get(source_id) -> TelemetrySource`

- [x] **Step 1: Write failing catalogue tests**

```python
def test_loads_hotel_and_social_network_application_packs():
    catalog = ApplicationCatalog.from_directory(APPLICATIONS, SOURCES)
    assert [item.application_id for item in catalog.list_applications()] == [
        "hotel-reservation", "social-network"
    ]
    assert catalog.get("hotel-reservation").namespace == "test-hotel-reservation"

def test_rejects_unknown_telemetry_source(tmp_path):
    write_application(tmp_path, telemetry_source="missing")
    with pytest.raises(ApplicationCatalogConfigurationError, match="unknown telemetry source"):
        ApplicationCatalog.from_directory(tmp_path, SOURCES)

def test_public_application_data_excludes_evaluation_ground_truth():
    public = ApplicationCatalog.from_directory(APPLICATIONS, SOURCES).get(
        "hotel-reservation"
    ).model_dump(mode="json")
    assert "expected_root_cause" not in json.dumps(public)
```

- [x] **Step 2: Run RED**

Run: `.venv/Scripts/python.exe -m pytest tests/unit/lab/test_application_catalog.py -q`

Expected: import failure for `aiops_its.lab.application_catalog`.

- [x] **Step 3: Implement strict models and duplicate/reference validation**

```python
class TelemetrySource(FrozenModel):
    source_id: IdentifierString
    type: Literal["prometheus"]
    url: AnyHttpUrl

class LabApplication(FrozenModel):
    application_id: IdentifierString
    display_name: NonBlankString
    runtime: Literal["aiopslab_kubernetes"]
    namespace: KubernetesNamespace
    telemetry_source: IdentifierString
    frontend: FrontendEndpoint
    services: tuple[ApplicationService, ...]
    signals: CanonicalSignals
    log_type: IdentifierString
```

Load YAML with duplicate-key detection, reject duplicate application/source IDs, validate every source reference, and return applications sorted by ID.

- [x] **Step 4: Add Hotel Reservation and Social Network packs**

Use namespaces and frontends read from AIOpsLab metadata:

```yaml
application_id: hotel-reservation
display_name: Hotel Reservation
runtime: aiopslab_kubernetes
namespace: test-hotel-reservation
telemetry_source: aiopslab-cluster
frontend: {service: frontend, port: 5000}
services:
  - {service_id: geo, aliases: [hotel-geo-service]}
signals:
  traffic: app_http_requests_rate1m
  errors: app_http_errors_ratio1m
  latency_p95: app_http_request_duration_p95
  saturation: app_container_cpu_ratio
log_type: application_json
```

Social Network uses namespace `test-social-network`, frontend `nginx-thrift:8080`, and includes `user-service`.

- [x] **Step 5: Add settings paths and run GREEN**

Add `LAB_APPLICATIONS_PATH` and `TELEMETRY_SOURCES_PATH` to `Settings`, then run:

`.venv/Scripts/python.exe -m pytest tests/unit/lab/test_application_catalog.py tests/unit/lab/test_catalog.py -q`

Expected: all selected tests pass.

### Task 2: Named Prometheus Source Routing

**Files:**
- Create: `src/backend/aiops_its/telemetry/prometheus.py`
- Create: `src/backend/aiops_its/telemetry/__init__.py`
- Modify: `src/backend/aiops_its/bff/telemetry.py`
- Modify: `src/backend/aiops_its/rca/evidence.py`
- Test: `tests/unit/telemetry/test_prometheus_sources.py`

**Interfaces:**
- Consumes: `TelemetrySourceCatalog.get(source_id)`
- Produces: `PrometheusClientFactory.client(source_id: str) -> PrometheusClient`
- Produces: `PrometheusClient.query(query: str)` and `query_range(query, start, end, step)`

- [x] **Step 1: Write RED tests for source selection and unknown IDs**

```python
def test_factory_routes_aiopslab_to_configured_url():
    factory = PrometheusClientFactory(source_catalog)
    assert factory.client("aiopslab-cluster").base_url == "http://prometheus-server.observe.svc.cluster.local"

def test_factory_rejects_unknown_source():
    with pytest.raises(TelemetrySourceNotFoundError):
        factory.client("missing")
```

- [x] **Step 2: Run RED**

Run: `.venv/Scripts/python.exe -m pytest tests/unit/telemetry/test_prometheus_sources.py -q`

Expected: import failure for the new telemetry package.

- [x] **Step 3: Implement the factory and source-specific clients**

The client accepts only a validated catalogue URL, uses bounded timeouts, checks Prometheus response status, and returns typed unavailable errors rather than silently switching sources.

- [x] **Step 4: Route BFF and RCA through source identity**

Add optional `source_id` to dashboard/query endpoints and resolve RCA source from the alert's application catalogue binding. Keep `vietops-local` as the explicit compatibility default for non-lab alerts.

- [x] **Step 5: Run GREEN and existing evidence tests**

Run: `.venv/Scripts/python.exe -m pytest tests/unit/telemetry tests/unit/rca/test_evidence_collector.py -q`

Expected: all selected tests pass.

### Task 3: Canonical Prometheus Recording and Alert Rules

**Files:**
- Create: `config/prometheus/recording_rules/aiopslab.yaml`
- Create: `config/prometheus/alert_rules/aiopslab.yaml`
- Modify: `infra/local/prometheus/prometheus.yml`
- Test: `tests/unit/telemetry/test_prometheus_rule_files.py`

**Interfaces:**
- Consumes: canonical signal IDs from each `LabApplication`
- Produces: `app:http_requests:rate1m`, `app:http_errors:ratio1m`, `app:http_request_duration:p95`, `app:container_cpu:ratio`, `app:kube_available_replicas:count`, and `app:kube_restarts:increase5m`

- [x] **Step 1: Write RED structural and label-safety tests**

```python
def test_recording_rules_define_every_catalog_signal():
    assert referenced_signal_names(application_catalog) <= recording_rule_names(RULES)

def test_rules_preserve_bounded_identity_labels_without_run_id():
    text = RULES.read_text()
    assert "application" in text and "namespace" in text and "service" in text
    assert "benchmark_run_id" not in text
```

- [x] **Step 2: Run RED, add rules, then run `promtool check rules`**

Run the unit test first and confirm missing-file failure. Then add rules based on Istio, kube-state-metrics, and container metrics, using `or` branches only where upstream metric availability differs.

- [x] **Step 3: Add alert rules through Alertmanager**

Rules must label `application`, `service`, `namespace`, `environment`, `severity`, and `log_type`. They cannot contain expected fault or expected root cause.

- [x] **Step 4: Run GREEN**

Run: `.venv/Scripts/python.exe -m pytest tests/unit/telemetry/test_prometheus_rule_files.py -q`

Run: `docker run --rm -v <absolute-config-path>:/config prom/prometheus:v2.50.1 promtool check rules /config/prometheus/recording_rules/aiopslab.yaml /config/prometheus/alert_rules/aiopslab.yaml`

Expected: unit tests pass and promtool reports success for both files.

### Task 4: Isolated AIOpsLab Runtime API

**Files:**
- Create: `AIOpsLab/aiopslab/runtime.py`
- Modify: `AIOpsLab/service.py`
- Test: `AIOpsLab/tests/runtime/test_runtime.py`
- Test: `AIOpsLab/tests/runtime/test_runtime_api.py`

**Interfaces:**
- Produces: `POST /runs`, `GET /runs/{id}`, `POST /runs/{id}/cancel`, `POST /runs/{id}/recover`
- Produces: runtime states `PREPARING`, `BASELINE_READY`, `WORKLOAD_RUNNING`, `FAULT_ACTIVE`, `RECOVERING`, `RECOVERED`, `FAILED`

- [x] **Step 1: Write RED tests for run creation and per-namespace exclusion**

```python
def test_start_rejects_second_mutating_run_for_namespace(runtime):
    first = runtime.start("misconfig_app_hotel_res-detection-1")
    with pytest.raises(NamespaceBusyError):
        runtime.start("pod_failure_hotel_res-detection-1")
    runtime.recover(first.run_id)
```

- [x] **Step 2: Run RED and implement the runtime manager with an injected executor boundary**

Use an executor boundary so unit tests do not require Kubernetes. Persist in-memory runtime execution state initially; VietOps PostgreSQL remains the durable system of record.

- [x] **Step 3: Guarantee idempotent recovery**

Recovery calls the problem's `recover_fault()` at most once concurrently and returns the existing recovered receipt on repeated calls.

- [x] **Step 4: Add strict API DTOs and cancellation**

Only allow problem IDs from `ProblemRegistry`; redact command output and never return evaluator ground truth.

- [x] **Step 5: Run GREEN**

Run: `AIOpsLab/.venv/Scripts/python.exe -m pytest AIOpsLab/tests/runtime -q` when that environment exists; otherwise use AIOpsLab's Poetry environment and report the exact blocker.

### Task 5: Durable VietOps Lab-Run State Machine

**Files:**
- Create: `src/backend/aiops_its/lab/models.py`
- Create: `src/backend/aiops_its/lab/repository.py`
- Create: `src/backend/aiops_its/lab/runtime_client.py`
- Create: `src/backend/aiops_its/lab/worker.py`
- Create: `src/backend/aiops_its/migrations/versions/006_lab_runs.py`
- Modify: `src/backend/aiops_its/lab/api.py`
- Modify: `src/backend/aiops_its/lab/runner.py`
- Test: `tests/unit/lab/test_run_state_machine.py`
- Test: `tests/integration/test_lab_run_worker.py`

**Interfaces:**
- Consumes: AIOpsLab runtime API and `PrometheusClientFactory`
- Produces: `LabRunStatus`, `LabRunRepository.claim_next()`, and `LabRunWorker.process(run_id)`
- Produces: `POST /api/v1/lab/runs`, `GET /api/v1/lab/runs/{id}`, and `POST /api/v1/lab/runs/{id}/cancel`

- [x] **Step 1: Write RED transition tests**

```python
def test_faulted_run_cannot_finish_without_recovery():
    run = run_in_state("OBSERVING", fault_injected=True)
    with pytest.raises(InvalidLabRunTransition):
        run.transition_to("COMPLETED")

def test_failure_after_injection_routes_through_recovery():
    run = run_in_state("OBSERVING", fault_injected=True)
    assert run.failure_transition("ALERT_TIMEOUT") == "RECOVERING"
```

- [x] **Step 2: Run RED and implement state invariants**

Implement the exact states and recovery statuses from the design spec. Store transition timestamps and typed failure codes.

- [x] **Step 3: Add migration/repository and PostgreSQL polling claim**

Use `SELECT ... FOR UPDATE SKIP LOCKED`; enforce at most one active mutating run per telemetry source/application/namespace tuple.

- [x] **Step 4: Replace direct telemetry alerts with asynchronous orchestration**

Fixture provider remains test-only. Telemetry mode starts the runtime and waits for a matching Alertmanager-originated alert persisted by normal ingestion. It must never call `AlertService.ingest_alertmanager_payload`.

- [x] **Step 5: Implement baseline, observation, timeout, and recovery gates**

Each boundary persists a typed error. A `finally` path attempts idempotent recovery whenever `fault_injected` is true.

- [x] **Step 6: Run GREEN and migration tests**

Run: `.venv/Scripts/python.exe -m pytest tests/unit/lab/test_run_state_machine.py tests/integration/test_lab_run_worker.py tests/integration/test_database_migrations.py -q`

Expected: all selected tests pass.

### Task 6: Application-Aware Dashboard and Run UI

**Files:**
- Modify: `src/backend/aiops_its/bff/api.py`
- Modify: `src/backend/aiops_its/bff/telemetry.py`
- Modify: `src/web/src/api/types.ts`
- Modify: `src/web/src/features/dashboard/DashboardPage.tsx`
- Modify: `src/web/src/features/dashboard/GoldenSignalsPanel.tsx`
- Modify: `src/web/src/features/dashboard/api.ts`
- Modify: `src/web/src/features/lab/LabPage.tsx`
- Remove: `src/web/src/features/lab/RealServicePanel.tsx`
- Test: `src/web/src/features/dashboard/DashboardPage.test.tsx`
- Test: `src/web/src/features/lab/LabPage.test.tsx`

**Interfaces:**
- Consumes: application catalogue DTOs, named telemetry sources, and durable lab-run DTOs
- Produces: source/application/service filters and run phase timeline

- [x] **Step 1: Write RED UI tests**

```typescript
it('scopes Golden Signals to the selected AIOpsLab application', async () => {
  renderDashboard();
  await user.selectOptions(screen.getByLabelText('Ứng dụng'), 'hotel-reservation');
  expect(fetchDashboardOverview).toHaveBeenLastCalledWith({
    sourceId: 'aiopslab-cluster', applicationId: 'hotel-reservation'
  });
});

it('shows baseline fault alert RCA and recovery phases', async () => {
  renderLabRun({ state: 'RECOVERING' });
  expect(screen.getByText('Đang phục hồi')).toBeInTheDocument();
});
```

- [x] **Step 2: Run RED**

Run: `pnpm test -- --run src/features/dashboard/DashboardPage.test.tsx src/features/lab/LabPage.test.tsx`

- [x] **Step 3: Implement filters and canonical queries**

The frontend sends identifiers only. Backend maps canonical signal IDs to validated PromQL; raw application-provided PromQL never comes from the browser.

- [x] **Step 4: Replace the sample-service control panel with run lifecycle**

Show live phases, typed failures, recovery status, and a link to the filtered dashboard time window. Label fixture runs `Offline fixture` wherever retained.

- [ ] **Step 5: Run GREEN and build**

Run: `pnpm test -- --run`

Run: `pnpm build`

Expected: all frontend tests and production build pass.

### Task 7: Real Hotel Reservation and Social Network Acceptance

**Files:**
- Modify: `config/lab/suites/aiopslab.yaml`
- Modify: `infra/local/compose.yaml`
- Modify: `README.md`
- Create: `tests/e2e/test_aiopslab_real_telemetry.py`

**Interfaces:**
- Consumes: all earlier tasks and populated `AIOpsLab/aiopslab-applications`
- Produces: one real E2E scenario per application with captured run IDs and boundary timings

- [ ] **Step 1: Initialize and verify the AIOpsLab application submodule**

Run: `git -C AIOpsLab submodule update --init --recursive aiopslab-applications`

Verify both referenced Helm chart paths and workload Lua scripts exist before changing scenario modes.

- [x] **Step 2: Convert only executable scenarios to telemetry mode**

Add `application_id`, AIOpsLab `problem_id`, baseline timeout, alert timeout, and recovery timeout. Remove fixture observations from telemetry scenarios.

- [x] **Step 3: Make sample-service optional**

Put `sample-service` and its demo-only dependency chain behind a Compose `demo` profile without breaking the core API, database, Loki, or notification services.

- [ ] **Step 4: Run Hotel Reservation acceptance**

Use `misconfig_app_hotel_res-detection-1`. Assert baseline telemetry, visible signal change, Alertmanager-originated ingestion, live-only RCA evidence, successful recovery, and resolved alert.

- [ ] **Step 5: Run Social Network acceptance**

Use `k8s_target_port-misconfig-detection-1`. Assert the same boundaries and confirm the affected `user-service` identity.

- [ ] **Step 6: Run full verification**

Backend: `.venv/Scripts/python.exe -m pytest tests -q`

Frontend: `pnpm test -- --run` and `pnpm build`

Static: `.venv/Scripts/python.exe -m compileall -q src/backend`

Compose: `docker compose -f infra/local/compose.yaml config --quiet`

E2E: `.venv/Scripts/python.exe -m pytest tests/e2e/test_aiopslab_real_telemetry.py -v`

Report each command separately. Only the final E2E command can establish that the real benchmark path works.
