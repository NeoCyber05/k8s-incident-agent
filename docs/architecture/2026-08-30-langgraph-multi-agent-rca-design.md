# aiops-its LangGraph Multi-Agent RCA Design

**Date:** 2026-08-30

**Status:** Approved direction; bounded implementation in progress

**Scope:** Alert-to-RCA-to-Telegram/on-call workflow and future AIOpsLab evaluation

**Primary framework:** LangGraph

**Implementation status (2026-08-30):** The first bounded slice is now present
in `aiops_its.agent.incident.graph` and the isolated AIOpsLab protocol is in
`aiops_its.agent.benchmark`. Configuration-driven service/signal and metric
resolution lives in `aiops_its.rca.service_registry`, with heterogeneous log
collection in `aiops_its.rca.evidence`. The existing `RcaService` remains the
compatibility owner of database/report/notification side effects until the
graph runtime is promoted behind that seam.

The promotion seam is controlled by `RCA_USE_LANGGRAPH` (default `false` in
the local stack). When enabled, `RcaService` persists the bounded evidence
first, then invokes the production graph with that same bundle; this avoids a
second Prometheus/Loki query while preserving the existing report and
notification transaction boundary.

Telegram remains the default notification channel. The provider-neutral
`ONCALL` webhook adapter is implemented but disabled by default; enabling
`ONCALL_ENABLED` creates a second, independently deduplicated delivery attempt.

**Out of scope for this phase:** CrewAI, autonomous production remediation, Kafka/Redpanda migration

## 1. Decision

aiops-its will use LangGraph as the execution runtime for a multi-agent incident investigation workflow.

The design has one shared **Agent Kernel** and two runtime modules:

1. **Production Incident Graph** — starts from a normalized Alertmanager alert, gathers bounded evidence directly from aiops-its adapters, produces a structured RCA report, and requests notification.
2. **AIOpsLab Benchmark Graph** — implements AIOpsLab's iterative `get_action(observation) -> action` contract and emits exactly one benchmark action per turn.

The two runtime modules share schemas, prompts, evidence normalization, finding synthesis, hypothesis ranking, critique policy, model adapter, token budgets, and tracing. They do not share their outer orchestration because production and AIOpsLab have different execution protocols.

CrewAI is not part of the initial implementation. LangGraph already owns routing, state, checkpointing, retries, and subgraphs. Adding CrewAI now would introduce a second orchestration model without a demonstrated need.

## 2. Constraints preserved from the current MVP

- Prometheus owns metrics and threshold rules.
- Alertmanager triggers the aiops-its webhook.
- Grafana Alloy sends logs to Loki.
- PostgreSQL records remain the active work queues:
  - `RcaRun(QUEUED)` for investigation work.
  - `NotificationAttempt(PENDING/RETRYING)` for delivery work.
- `RcaRun` remains the business lifecycle record. LangGraph checkpoints are execution state, not a replacement for the domain record.
- PromQL, LogQL, and future TraceQL queries come from allow-listed templates. Alert payloads never provide arbitrary queries.
- Alerts identify the affected service and signal family; they do not select parsers or carry a mandatory `log_type`.
- An incident may contain evidence from multiple services, containers, and log formats.
- Evidence is bounded, redacted, checksummed, and persisted with provenance.
- LLM output remains Pydantic-validated and every root-cause claim cites known evidence IDs.
- The production agent recommends actions but cannot execute shell, kubectl, or infrastructure mutations.
- Notification delivery remains outside the LLM graph and must be idempotent.

## 3. System shape

```mermaid
flowchart LR
    subgraph Production
        P[Prometheus] --> AM[Alertmanager]
        AM --> API[Alert ingestion]
        API --> Q[(RcaRun QUEUED)]
        Q --> PG[Production Incident Graph]
        PG --> RR[(RCA report)]
        RR --> NP[Notification Policy]
        NP --> TG[Telegram adapter]
        NP --> OC[On-call adapter]
    end

    subgraph Shared Agent Kernel
        SC[Typed schemas]
        EP[Evidence policy]
        PR[Prompt registry]
        HR[Hypothesis ranker]
        CR[Evidence critic]
        LM[LiteLLM adapter]
        OT[Tracing and budgets]
    end

    subgraph Benchmark
        AO[AIOpsLab orchestrator] --> BA[Benchmark Agent Adapter]
        BA --> BG[Benchmark Task Graph]
        BG --> BA
        BA --> AO
    end

    PG --> SC
    PG --> EP
    PG --> PR
    PG --> HR
    PG --> CR
    PG --> LM
    PG --> OT
    BG --> SC
    BG --> EP
    BG --> PR
    BG --> HR
    BG --> CR
    BG --> LM
    BG --> OT
```

## 4. Agent roles

Not every graph node is an LLM agent. Deterministic work remains deterministic so the graph is auditable and inexpensive.

| Role | Type | Responsibility | May call tools |
|---|---|---|---|
| Service Context Resolver | Deterministic node | Resolve application, services, dependencies, workloads, and telemetry profile bindings | Service registry and discovery adapters |
| Investigation Supervisor | Deterministic node | Select evidence branches from alert/task context and enforce budgets | No |
| Metric Investigator | Specialist agent | Interpret metric series and produce evidence-backed metric findings | Read-only metric templates |
| Log Investigator | Specialist agent | Interpret normalized log patterns and produce evidence-backed log findings | Read-only log templates |
| Trace Investigator | Optional specialist agent | Find latency/error propagation paths | Read-only trace templates |
| Topology/Change Investigator | Optional specialist agent | Correlate dependencies and recent deployments/config changes | Read-only topology/change adapters |
| RCA Synthesizer | Specialist agent | Rank cross-source hypotheses and explain causal chains | No new tools by default |
| Evidence Critic | Specialist agent | Reject unsupported, contradictory, stale, or uncited hypotheses | No |
| Action Recommender | Specialist agent | Propose diagnostic and mitigation actions with risk labels | Knowledge/runbook retrieval only |
| Finalizer | Deterministic node | Validate schema, persist report, transition run, request notification | Idempotent repositories |
| Notification Policy | Deterministic module outside graph | Select channels, recipients, escalation, templates, and dedup keys | Telegram/on-call adapters |

### Why Detection is not a production LLM agent

In the current production journey, Prometheus has already detected a threshold violation before the graph starts. Repeating binary anomaly detection with an LLM would add latency and ambiguity. The graph may check alert validity and evidence sufficiency, but it does not override the source alert.

AIOpsLab has an explicit Detection benchmark task, so the Benchmark Task Graph exposes a detection mode using the shared investigators and a benchmark-specific submission mapper.

## 5. Production Incident Graph

```mermaid
flowchart TD
    S([START]) --> LC[load_incident_context]
    LC --> SR[resolve_service_context]
    SR --> PI[plan_investigation]
    PI --> D{dispatch evidence branches}
    D --> ME[collect_metric_evidence]
    D --> LE[collect_log_evidence]
    D --> TE[collect_trace_evidence]
    D --> CE[collect_topology_change_evidence]
    ME --> MI[metric_investigator]
    LE --> LI[log_investigator]
    TE --> TI[trace_investigator]
    CE --> CI[topology_change_investigator]
    MI --> J[join_findings]
    LI --> J
    TI --> J
    CI --> J
    J --> E{usable evidence?}
    E -->|no| ID[mark_insufficient_data]
    E -->|yes| RS[rca_synthesizer]
    RS --> EC[evidence_critic]
    EC --> V{valid and grounded?}
    V -->|revise; max 1| RS
    V -->|no after retry| F[mark_failed]
    V -->|yes| AR[action_recommender]
    AR --> FR[finalize_report]
    ID --> X([END])
    F --> X
    FR --> X
```

### Routing rules

1. Metric and log branches are always attempted for an alert-backed run.
2. Trace runs only when trace context exists or the alert family is latency/error propagation.
3. Topology/change runs only when adapters are configured and the alert references a known service or device.
4. Branches execute independently. One provider failure is recorded in `unavailable_sources` and does not fail the whole run.
5. At least one usable evidence item is required for synthesis.
6. Critique may cause one synthesis revision. There is no unbounded reflection loop.
7. Finalization is idempotent by `run_id` and report version.

## 6. Shared graph state

All checkpointed values must be JSON-serializable. Raw credentials, raw unbounded logs, database sessions, HTTP clients, and model objects are never stored in graph state.

```python
class InvestigationState(TypedDict):
    # Identity and runtime
    run_id: str
    thread_id: str
    runtime_mode: Literal["PRODUCTION", "BENCHMARK"]
    graph_version: str
    prompt_version: str

    # Input context
    alert: dict | None
    benchmark_task: dict | None
    capabilities: list[str]
    budget: dict

    # Investigation
    service_contexts: list[dict]
    investigation_plan: dict
    evidence_queries: list[dict]
    evidence_refs: Annotated[list[dict], operator.add]
    findings: Annotated[list[dict], operator.add]
    unavailable_sources: Annotated[list[str], operator.add]
    node_errors: Annotated[list[dict], operator.add]

    # Reasoning output
    hypotheses: list[dict]
    critique: dict | None
    revision_count: int
    suggested_actions: list[dict]
    final_report: dict | None

    # Audit and cost
    usage: dict
    node_trace: Annotated[list[dict], operator.add]
```

### Core typed contracts

`EvidenceReference`

- `id`, `source`, `query_template_id`, sanitized parameters, time range.
- application/service/workload identity and parser/query profile ID plus version.
- checksum, freshness, redacted excerpt, parsed semantic values.
- collection status and error code.

`SpecialistFinding`

- `source`, concise claim, affected entities, anomaly signals.
- evidence IDs, confidence, limitations, observed time window.

`RootCauseHypothesis`

- rank, title, causal explanation, affected entities.
- evidence IDs, supporting and contradicting evidence IDs.
- confidence and uncertainty reason.
- AIOpsLab-compatible optional taxonomy: `system_level`, `fault_type`.

`CritiqueResult`

- `valid`, issue codes, unsupported claims, invalid citations.
- stale/contradictory evidence, requested revision targets.

`SuggestedAction`

- priority, action, reason, risk.
- `action_kind`: `DIAGNOSTIC`, `MITIGATION_PROPOSAL`, or `ESCALATION`.
- `requires_approval` is always true for production mutations.

## 7. Service Intelligence Registry

The agent must not encode knowledge of one sample service, one alert name, or one log format. A **Service Intelligence Registry** resolves stable service identity and telemetry capabilities before evidence planning.

### What AIOpsLab contributes

AIOpsLab models several different applications, including Hotel Reservation, Social Network, Astronomy Shop, Train Ticket, Flight Ticket, Flower, and TiDB. Its application metadata separates:

- Human/LLM-readable application name and description.
- Kubernetes namespace.
- Supported business operations.
- Deployment metadata.

At runtime, its observers discover pod and service names from the selected namespace rather than assuming one fixed microservice list.

aiops-its adopts the metadata-plus-discovery pattern, but does not copy AIOpsLab's application deployment subclasses or application-specific log processing. The registry is configuration-driven and provider-neutral.

### Registry hierarchy

```text
ApplicationDescriptor
  ├── application_id, display_name, description, operations
  ├── environments / namespaces
  └── ServiceDescriptor[]
        ├── service_id, aliases, kind, owners
        ├── workload matchers (labels, container, Compose service)
        ├── dependency references
        └── TelemetryBinding[]
              ├── source: metric | log | trace | topology | change
              ├── profile_id + profile_version
              ├── matcher and priority
              └── allowed query templates
```

`ServiceDescriptor` is logical and stable. A discovery adapter produces ephemeral `ServiceInstance` values such as pods, containers, hosts, or device endpoints. This prevents pod restarts from creating new logical services.

### Discovery adapters

- `StaticServiceDiscoveryAdapter` for local YAML and tests.
- `ComposeServiceDiscoveryAdapter` for the current local MVP.
- `KubernetesServiceDiscoveryAdapter` for AIOpsLab and future clusters.
- Future CMDB/ITS inventory adapter for hosts, cameras, gateways, and network devices.

Discovery merges with configured metadata; it never silently invents owners, dependencies, or parser rules.

### Service resolution order

1. Exact stable `service_id` supplied by a trusted normalized alert.
2. Match normalized labels/aliases against the registry.
3. Match discovered workload labels, namespace, container, or Compose service.
4. Produce an explicit `unknown-service` context and collect only safe generic evidence.

Resolution records the selected rule and confidence for audit. The LLM does not resolve service identity from free text when deterministic metadata is available.

### Multi-format log binding

A service is not assigned exactly one `log_type`. It can have multiple ordered log bindings, for example:

```yaml
applications:
  hotel-reservation:
    display_name: Hotel Reservation
    environments:
      benchmark:
        namespaces: [test-hotel-reservation]
    services:
      frontend:
        aliases: [frontend, hotel-frontend]
        kind: grpc_web
        workloads:
          - match: {container: frontend}
            telemetry:
              logs:
                - profile: go_logfmt@1
                  templates: [errors, timeouts]
          - match: {container: nginx}
            telemetry:
              logs:
                - profile: nginx_access@1
                  templates: [http_errors, slow_requests]
      geo:
        kind: grpc_backend
        dependencies: [mongodb-geo]
        workloads:
          - match: {container: geo}
            telemetry:
              logs:
                - profile: go_plain@1
                  templates: [errors, grpc_failures]
```

The same incident can therefore query and normalize Nginx, Go, Java, Python, database, and sidecar streams together.

### Parser selection

Parser selection is deterministic and uses this precedence:

1. Collector-assigned `log_profile` label.
2. Exact service/workload binding from the registry.
3. Deterministic content detection among configured profiles, with a confidence threshold.
4. `raw_text` fallback with `parse_status=FALLBACK`.

An LLM never selects or supplies a parser expression. Unknown formats remain visible as bounded raw evidence instead of being discarded.

The existing `LogProfileRegistry` is a useful foundation because it already validates JSON, logfmt, regexp, pattern, and raw parsers, enforces allow-listed query templates, and provides an explicit raw fallback. The migration changes its scope:

- Replace the one-service-to-one-default-profile assumption with one workload-to-many ordered bindings.
- Version profiles as `profile_id@version` so historical evidence remains reproducible.
- Remove `sample-service` defaults from evidence clients.
- Move alert-name branching into `signal_families.yaml`.
- Keep parser validation, bounded label interpolation, redaction, and canonical field mapping.
- Add syslog and common runtime profiles as configuration or parser adapters, not branches in the graph.

### Canonical log event

Every parser emits the same semantic shape:

```python
class CanonicalLogEvent(BaseModel):
    timestamp: datetime | None
    severity: str
    message: str
    event_type: str
    application_id: str | None
    service_id: str | None
    instance_id: str | None
    environment: str | None
    trace_id: str | None
    span_id: str | None
    attributes: dict[str, JsonValue]
    profile_id: str
    profile_version: str
    parse_status: Literal["PARSED", "PARTIAL", "FALLBACK", "FAILED"]
```

Profile implementations may use JSON, logfmt, regexp, pattern, syslog, access-log, or raw parsing. Their interface is the canonical event, not a format-specific dictionary.

### Evidence planning by signal family

Current branches such as `if alert.alert_name == "HighRequestLatency"` must be replaced by configuration-driven signal families:

```yaml
signal_families:
  request_error_rate:
    metric_templates: [http_server_error_rate]
    log_intents: [errors, dependency_failures]
    dependency_depth: 1
  request_latency:
    metric_templates: [http_server_p95, downstream_latency]
    log_intents: [timeouts, slow_requests]
    trace_templates: [critical_path_errors]
    dependency_depth: 1
```

Prometheus rules attach `signal_family` and stable service labels. The Evidence Planner resolves those intents through each service's telemetry bindings and produces zero or more `EvidenceQuerySpec` values. Unknown alert names can still use a generic evidence plan.

## 8. Evidence Gateway

The Evidence Gateway is a deep module. Its interface receives incident context plus an evidence plan and returns a bounded evidence bundle. Callers do not know provider query syntax, redaction rules, retry policy, or byte budgets.

Production adapters:

- `PrometheusEvidenceAdapter`
- `LokiEvidenceAdapter`
- `TraceEvidenceAdapter` — optional
- `TopologyEvidenceAdapter` — optional
- `DeploymentChangeAdapter` — optional
- In-memory fake adapters for tests

The gateway receives a list of `EvidenceQuerySpec` values. It does not assume one service or one log profile per call. Results from heterogeneous profiles are normalized and joined by stable service identity, time window, and trace/correlation IDs when available.

Policy enforced inside the module:

- Query template allow-list.
- Sanitized interpolation parameters.
- Per-query timeout and global investigation deadline.
- Per-item and total-byte limits.
- Secret/PII redaction before persistence and LLM use.
- Provenance, checksum, freshness, and unavailable-source recording.
- Parallel fan-out with deterministic ordering at the join.

Specialist agents never receive an unrestricted HTTP, shell, PromQL, or LogQL tool.

## 9. Persistence and idempotency

### Business state

`RcaRun` keeps the coarse lifecycle:

```text
QUEUED -> COLLECTING_CONTEXT -> ANALYZING
       -> COMPLETED | FAILED | INSUFFICIENT_DATA
```

This remains the UI and worker-facing source of truth.

### Execution state

LangGraph uses a PostgreSQL checkpointer in separate tables/schema.

- Production thread ID: `rca:{run_id}:{graph_version}`
- Benchmark thread ID: `bench:{benchmark_session_id}:{problem_id}:{graph_version}`
- Checkpoints store references and bounded state, not full raw telemetry.
- A stale claimed `RcaRun` can be requeued; graph invocation resumes from its latest checkpoint.
- Graph version changes create a new thread namespace rather than silently resuming incompatible state.

### Side effects

- Provider calls and final persistence are idempotent tasks.
- `finalize_report` checks terminal state before writing.
- Report and notification request are committed in one database transaction.
- Notification dedup key becomes:

```text
{channel}:{recipient_scope}:{alert_id}:{run_id}:{template_version}
```

- Telegram and on-call delivery remain separate polling-worker operations and never execute during LLM replay.

## 10. Failure semantics and budgets

| Condition | Result |
|---|---|
| One evidence source unavailable | Continue; record missing source |
| All evidence sources empty/unavailable | `INSUFFICIENT_DATA` |
| Specialist output fails schema validation | Retry that specialist once |
| Synthesizer cites unknown evidence | Send to critic/revision once |
| Critique still rejects revised output | `FAILED` with stable error code |
| Primary model timeout/rate limit | LiteLLM fallback if configured and budget remains |
| Global deadline exceeded | Persist partial audit; terminal failure or insufficient data based on collected evidence |
| Worker crash | Resume from checkpoint after claim recovery |
| Notification provider failure | Notification retry; RCA remains completed |

Initial default budgets:

- Global production investigation deadline: 30 seconds.
- Evidence fan-out: 5 seconds per provider.
- Maximum two LLM attempts per specialist node.
- Maximum one synthesis revision.
- Maximum five suggested actions.
- Token budgets are configured per node and recorded in usage telemetry.

The current business target of RCA under 10 seconds should be treated as a future measured objective, not a claim. The first implementation should expose p50/p95 latency before setting a hard SLO.

## 11. Notification Policy and on-call

Notification routing is deterministic and outside the agent graph.

Initial policy:

| Alert condition | Telegram | On-call | UI/SSE |
|---|---:|---:|---:|
| Critical / P1-P2 | Yes | Yes | Yes |
| Warning / P3 | Yes | Configurable | Yes |
| RCA failed or insufficient data | Yes, marked incomplete | Critical only | Yes |
| Resolved | Update/close notification | Resolve incident if supported | Yes |

The on-call seam is provider-neutral. The current adapter posts the structured
payload to `ONCALL_WEBHOOK_URL`; a PagerDuty, Opsgenie, or internal schedule
gateway can sit behind that endpoint. `ONCALL_ENABLED` is intentionally
opt-in, and provider selection does not leak into RCA graph state.

The notification payload contains:

- Alert identity, severity, service/environment, and lifecycle.
- RCA summary, top hypotheses and confidence.
- Evidence links/references, not full raw logs.
- Suggested actions and their risks.
- Missing/unavailable data.
- Dashboard URL and acknowledgement link when available.

## 12. AIOpsLab benchmark integration

### Benchmark contract

AIOpsLab calls:

```python
await agent.get_action(observation: str) -> str
```

The returned string must contain exactly one markdown code block with one action such as `get_logs(...)`, `get_metrics(...)`, or `submit(...)`. The environment executes the action and supplies its result as the next observation.

Therefore, aiops-its needs a benchmark adapter rather than calling the production graph directly.

```mermaid
sequenceDiagram
    participant O as AIOpsLab Orchestrator
    participant A as AiopsItsBenchmarkAgent
    participant G as Benchmark Task Graph
    participant K as Shared Agent Kernel

    O->>A: get_action(task text / env observation)
    A->>G: append observation, resume thread
    G->>K: interpret evidence and select one intent
    K-->>G: ToolIntent or SubmissionIntent
    G-->>A: typed decision
    A-->>O: one fenced AIOpsLab action
    O->>O: execute action and evaluate submission
```

### Benchmark graph state

In addition to shared state:

- `benchmark_session_id`, `problem_id`, task family.
- available actions and their benchmark descriptions.
- observation/action history.
- step number and maximum steps.
- pending `ToolIntent` or `SubmissionIntent`.
- benchmark capability profile.

### Task mapping

| AIOpsLab task | Shared reasoning output | Submission mapper |
|---|---|---|
| Detection | anomaly decision plus confidence | `submit("Yes")` or `submit("No")` |
| Localization | ranked affected entities | `submit(["service-a", ...])` |
| Analysis | top hypothesis taxonomy | `submit({"system_level": ..., "fault_type": ...})` |
| Mitigation | benchmark-only action policy | tool actions followed by `submit()` |

### Tool capability separation

```text
PRODUCTION_READ
  - allow-listed evidence queries only

PRODUCTION_WRITE
  - disabled in this phase

BENCHMARK_READ
  - actions advertised by the current AIOpsLab task

BENCHMARK_WRITE
  - available only inside the isolated benchmark environment
  - must match the benchmark action registry
  - never importable by the production runtime wiring
```

The AIOpsLab `exec_shell` action must not become a production tool. For benchmark mitigation, the adapter may emit a benchmark-advertised write action only when `runtime_mode == BENCHMARK`, the exact action is in the current task capability set, and an explicit benchmark-write configuration flag is enabled.

### Fairness and reproducibility

Each benchmark run records:

- Repository revision, graph/prompt/schema version.
- Model/provider and decoding parameters.
- Problem ID, task family, seed where available.
- Step count, tool calls, input/output tokens.
- TTD, TTL, TTA, or TTM from AIOpsLab results.
- Node latency, retries, evidence sources, and terminal reason.

No production alert history, cached answer, or benchmark ground truth may enter the benchmark graph context.

### AIOpsLab application mapping

The benchmark adapter creates or selects an `ApplicationDescriptor` from AIOpsLab metadata and overlays live Kubernetes discovery for the current namespace. This supports benchmark applications with very different shapes:

- Small Go/gRPC applications such as Hotel Reservation.
- Thrift-based Social Network services.
- OpenTelemetry-instrumented Astronomy Shop with trace-rich evidence.
- Train Ticket with dozens of microservices.
- Database/operator-oriented workloads such as TiDB.

The adapter passes discovered services and advertised benchmark actions into the shared Agent Kernel. Application-specific names remain data in the registry; they do not create application-specific graph code.

## 13. Evaluation strategy

### AIOpsLab metrics

- Detection accuracy and TTD.
- Localization exact match, set precision/recall, top-k recall, and TTL.
- Analysis exact taxonomy match and TTA.
- Mitigation success, side-effect checks when available, and TTM.
- Steps and token usage already exposed by AIOpsLab.

### aiops-its offline metrics

- RCA top-1/top-3 accuracy against labeled incidents.
- Evidence citation precision and invalid citation rate.
- Groundedness: supported claims / total material claims.
- Calibration by confidence bucket.
- Evidence-source failure tolerance.
- End-to-end p50/p95 latency and token cost.
- Notification delivery latency and dedup rate.

### Production feedback

Operators can mark:

- Correct root cause.
- Useful but incomplete.
- Incorrect root cause.
- Suggested action accepted/rejected.
- Actual resolution and free-text correction.

Feedback is stored separately from prompts and is not automatically used as agent memory until reviewed.

## 14. Proposed source layout

```text
src/backend/aiops_its/
  agent/
    shared/
      contracts.py
    incident/
      state.py
      graph.py
      routing.py
      runtime.py
      nodes/
        context.py
        plan.py
        metric_investigator.py
        log_investigator.py
        trace_investigator.py
        topology_change_investigator.py
        synthesize.py
        critique.py
        recommend.py
        finalize.py
    benchmark/
      state.py
      protocol.py
      graph.py
      adapter.py
      task_mapper.py
      capabilities.py
    evidence/
      gateway.py
      contracts.py
      prometheus.py
      loki.py
      traces.py
      topology.py
    registry/
      contracts.py
      registry.py
      resolver.py
      profiles.py
      discovery/
        static.py
        compose.py
        kubernetes.py
    eval/
      metrics.py
      fixtures.py
  notifications/
    domain.py
    service.py
    telegram.py
    oncall.py
```

Existing `aiops_its.rca` domain, repository, persistence, and public response schemas remain in place initially. The new Agent Kernel sits behind the existing `RcaWorker -> RcaService.analyze_run(run_id)` seam.

Folder ownership is strict: `agent/incident` may import `agent/shared` and
RCA read-only adapters, but never `agent/benchmark`; `agent/benchmark` may
import shared contracts and benchmark-local modules, but never production
clients, repositories, or mutation tools. This prevents an AIOpsLab
`exec_shell` or benchmark-write capability from becoming importable from the
production worker.

Configuration is split by concern:

```text
config/
  service_catalog.yaml
  log_profiles.yaml
  metric_queries.yaml
  signal_families.yaml
```

Trace/topology catalogs remain future adapters; they are intentionally not
invented in the first local slice.

## 15. Implementation sequence

### Phase 1 — Graph skeleton behind the existing seam

- Add LangGraph and PostgreSQL checkpointer dependencies.
- Define typed state and contracts.
- Build a sequential graph matching current behavior.
- Preserve current `RcaService.analyze_run(run_id)` interface.
- Keep current report schema and all current tests passing.

### Phase 2 — Multi-agent evidence investigation

- Add Service Intelligence Registry and static/Compose discovery.
- Migrate alert routing from hard-coded names to signal families.
- Deepen current evidence implementation into Evidence Gateway.
- Add parallel metric and log branches.
- Add typed specialist findings and deterministic join.
- Expose node progress to the existing SSE path.

### Phase 3 — Synthesis, critique, and audit

- Add RCA Synthesizer, Evidence Critic, and one-revision route.
- Store graph/prompt/model versions and usage.
- Add node-level failure and grounding tests.

### Phase 4 — Notification routing and on-call

- Move Telegram choice out of RCA implementation.
- Add Notification Policy and provider-neutral on-call seam.
- Add escalation, acknowledgement, and multi-channel dedup tests.

Bounded slice delivered: `NotificationChannel.ONCALL`, a structured webhook
adapter, opt-in settings, and independent deduplication. Full policy,
escalation, and acknowledgement semantics remain follow-up work.

### Phase 5 — AIOpsLab adapter and benchmark suite

- Implement `AiopsItsBenchmarkAgent.get_action`.
- Map AIOpsLab application metadata and Kubernetes discovery into the service registry.
- Map Detection, Localization, and Analysis submissions first.
- Run AIOpsLab no-op smoke test and a small labeled scenario set.
- Add benchmark-write capability only when mitigation evaluation begins.
- Produce reproducible result artifacts by problem/model/graph version.

Bounded slice delivered: an isolated action protocol parser, capability/write
guard, one-action-per-turn LangGraph wrapper, and adapter history/step budget.
Application metadata mapping and end-to-end benchmark execution remain
follow-up work.

## 16. Acceptance criteria

The design is considered implemented when:

1. The existing local Alertmanager-to-Telegram scenario still passes.
2. A worker crash after at least one graph node resumes without duplicating the RCA report or notification.
3. Metric and log investigators execute independently and tolerate one unavailable source.
4. One incident can collect logs from at least two services and two parser profiles without graph-code changes.
5. Adding a new service or log format requires configuration plus a parser adapter only, not an `if service == ...` branch.
6. Unknown log profiles fall back to bounded `raw_text` with explicit resolution metadata.
7. Unknown evidence citations cannot reach a completed report.
8. The critic loop executes at most once.
9. Production wiring exposes no shell or infrastructure mutation tool.
10. Critical alerts create both Telegram and configured on-call attempts with stable dedup keys.
11. SSE or an explicit polling replacement shows graph and notification progress.
12. `AiopsItsBenchmarkAgent` passes AIOpsLab's integration shape and emits one valid action per turn.
13. The same benchmark adapter runs against at least two AIOpsLab applications without application-specific graph code.
14. Benchmark runs capture problem ID, versions, latency, steps, tokens, results, and terminal status.

## 17. AIOpsLab reference boundaries

Patterns adopted:

- Application metadata and human-readable summaries: [`Application`](../../AIOpsLab/aiopslab/service/apps/base.py).
- Multiple workload families and namespaces: [`service/metadata`](../../AIOpsLab/aiopslab/service/metadata/).
- Runtime pod/service discovery: [`observer`](../../AIOpsLab/aiopslab/observer/__init__.py).
- Parallel collection of logs, metrics, and traces: [`observe.py`](../../AIOpsLab/aiopslab/observer/observe.py).
- Detection, Localization, Analysis, and Mitigation task taxonomy: [`orchestrator/tasks`](../../AIOpsLab/aiopslab/orchestrator/tasks/).

Patterns not copied:

- Application-specific log post-processing such as a hard-coded Hotel Reservation processing call in AIOpsLab's log observer.
- Exporting all metrics/traces to files before reasoning.
- Free-form `exec_shell` as a production agent tool.
- Per-application deployment and fault-injection lifecycle inside the production agent runtime.

These remain benchmark/testbed concerns or examples of coupling that the Service Intelligence Registry is intended to remove.

## 18. Deferred decisions

- Choice of on-call provider.
- Trace backend and topology/change data source.
- Whether production remediation will ever be enabled.
- Whether CrewAI provides enough value for a future open-ended research subgraph.
- Kafka/Redpanda production event transport.
- Long-term incident knowledge retrieval and feedback-learning policy.

These decisions do not block the first four implementation phases.
