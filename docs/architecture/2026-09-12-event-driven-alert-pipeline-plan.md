# PostgreSQL-Woken Durable Alert Pipeline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace one-second idle polling in the `Alert -> RCA -> Telegram` path with a PostgreSQL-backed durable work queue that wakes workers immediately, survives lost wake signals and process crashes, and progressively updates one Telegram incident message.

**Architecture:** `AlertRecord`, `RcaRun`, and the first `NotificationAttempt` are persisted atomically. PostgreSQL `LISTEN/NOTIFY` is only a low-latency wake hint; queue rows remain the source of truth and workers retain a bounded safety sweep. RCA and notification workers claim due rows using `FOR UPDATE SKIP LOCKED`, leases, and fencing tokens, perform external work outside database transactions, then finish only when the fencing token still matches.

**Tech Stack:** Python 3.10+, FastAPI, SQLAlchemy Async 2.x, Alembic, PostgreSQL/asyncpg, LangGraph/LiteLLM, Telegram Bot API, Prometheus client, pytest/pytest-asyncio.

**Spec:** `CONTEXT.md` plus the approved decisions and invariants in this document.

## Global Constraints

- Phase 1 is limited to `Alert -> RCA -> Telegram`; do not build a generic application event bus.
- PostgreSQL rows are the durable source of truth. A `NOTIFY` payload never contains authoritative work data.
- Do not add Redis, RabbitMQ, Kafka, Redpanda, or another runtime dependency.
- Keep the historical inbox/outbox tables and compatibility adapters dormant; do not drop them in this migration.
- Do not call an external provider while a database transaction or row lock is open.
- State-changing remediation remains proposal-only and requires the existing Action Control Plane approval path.
- Queue processing is at-least-once. Telegram does not provide a caller-supplied idempotency key, so exactly-once external delivery must not be claimed.
- Every terminal write from a worker must be fenced by `claim_token`.
- Every worker performs a startup sweep, a sweep after listener reconnect, and a timed safety sweep even when no wake signal arrives.
- Tests using SQLite are focused behavior checks only. Claim concurrency, partial indexes, `SKIP LOCKED`, and `LISTEN/NOTIFY` require PostgreSQL integration tests.
- Do not stage, commit, push, branch, or delete data unless the operator explicitly authorizes that Git or destructive action.

---

## 1. Decision Record

### 1.1 Current state

The active ingestion path already commits an `AlertRecord` and `RcaRun(QUEUED)` together and deliberately creates no outbox row. The RCA and notification workers then poll PostgreSQL every second. Current claims use `FOR UPDATE SKIP LOCKED` and `claimed_at`, but they do not have a lease deadline, claim owner, or fencing token.

Current behavior has four operational gaps:

1. Idle workers query PostgreSQL every second.
2. The first Telegram notification is created only after RCA completes.
3. Retry rows have no `available_at`, so retrying work can be selected immediately in a tight loop.
4. A stale worker can still save after its work has been reclaimed because completion is not conditional on a claim token.

### 1.2 Adopted reference patterns

From Keep:

- Keep the webhook response independent from slow processing.
- Separate stable alert identity from a content hash used to detect meaningful changes.
- Send a small wake hint and make consumers fetch authoritative state.
- Instrument explicit stages such as normalization, deduplication, persistence, RCA, and notification.

From OnGrid:

- Combine an immediate wake path with a periodic fallback sweep.
- Claim work with a short row-lock transaction and conditional state transition.
- Persist delivery outcome per notification channel.
- Use expected-state updates and verify `rowcount == 1`.

Patterns explicitly not copied:

- Keep's optional Redis/ARQ dependency and crash-unsafe in-process thread-pool fallback.
- Keep's process-local notification throttle.
- OnGrid's notification retry query without a claim/lease.
- OnGrid's startup recovery that resets every running job regardless of lease ownership.

### 1.3 Target flow

```mermaid
flowchart TD
    AM[Alertmanager webhook] --> API[AlertService]
    API --> TX[(One PostgreSQL transaction)]
    TX --> A[AlertRecord]
    TX --> R[RcaRun: QUEUED]
    TX --> N[NotificationAttempt: INITIAL/PENDING]
    TX -. commit-delivered wake hint .-> W[aiops_work_available]

    W --> RW[RCA worker]
    W --> NW[Notification worker]
    SW[Bounded safety sweep] --> RW
    SW --> NW

    RW -->|claim + lease + token| R
    RW -->|external telemetry and LLM calls| RCA[RCA report]
    RCA -->|atomic completion| EN[NotificationAttempt: ENRICHMENT/PENDING]
    EN -. wake hint .-> W

    NW -->|claim + lease + token| N
    NW --> TG[Telegram send/edit]
    TG --> NT[NotificationThread]

    AM -->|resolved transition| RS[NotificationAttempt: RESOLVED/PENDING]
    RS -. wake hint .-> W
```

### 1.4 Delivery semantics

- Queue state transitions are idempotent and fenced.
- Wake signals may be duplicated or lost without losing durable work.
- `INITIAL`, `ENRICHMENT`, and `RESOLVED` are independent, replay-safe notification phases.
- A newer pending phase supersedes older pending/retrying phases for the same `(run_id, channel)`.
- If a Telegram thread exists, `ENRICHMENT` and `RESOLVED` edit it. If it does not exist, the worker sends a complete message for the current phase and creates the thread.
- A crash after Telegram accepts a send but before the receipt commits can cause a duplicate initial message. Record this as a known at-least-once boundary; fencing prevents stale database writes but cannot make an external HTTP side effect transactional.

---

## 2. Data Model

### 2.1 `alert_record` additions

| Column | Type | Rule |
|---|---|---|
| `last_seen_at` | `TIMESTAMPTZ NOT NULL` | Updated for every accepted heartbeat |
| `content_hash` | `VARCHAR(64) NOT NULL` | SHA-256 of canonical mutable alert content |

The provider fingerprint identifies the alert. `content_hash` identifies whether severity, labels, or allow-listed annotations changed. An identical firing heartbeat updates only `last_seen_at`; it creates no new RCA or notification work.

### 2.2 `rca_run` additions

| Column | Type | Rule |
|---|---|---|
| `available_at` | `TIMESTAMPTZ NOT NULL` | Earliest claim time |
| `lease_expires_at` | `TIMESTAMPTZ NULL` | Reclaim boundary |
| `claim_token` | `VARCHAR(64) NULL` | Random UUID fencing token |
| `claimed_by` | `VARCHAR(128) NULL` | Worker instance identifier |
| `attempt` | `INTEGER NOT NULL DEFAULT 0` | Incremented atomically on claim |
| `last_error` | `TEXT NULL` | Redacted operational failure |
| `updated_at` | `TIMESTAMPTZ NOT NULL` | Queue transition timestamp |

Keep `claimed_at` for compatibility during this migration. New recovery logic uses `lease_expires_at`, not `claimed_at - fixed_duration`.

### 2.3 `notification_attempt` additions

| Column | Type | Rule |
|---|---|---|
| `phase` | `VARCHAR(32) NOT NULL` | `INITIAL`, `ENRICHMENT`, or `RESOLVED` |
| `source_revision` | `INTEGER NOT NULL` | Alert/RCA revision used to render content |
| `available_at` | `TIMESTAMPTZ NOT NULL` | Retry schedule |
| `lease_expires_at` | `TIMESTAMPTZ NULL` | Reclaim boundary |
| `claim_token` | `VARCHAR(64) NULL` | Random UUID fencing token |
| `claimed_by` | `VARCHAR(128) NULL` | Worker instance identifier |

Add terminal state `SUPERSEDED`. The deduplication key is:

```text
{channel}:{alert_id}:{run_id}:{phase}:{source_revision}:{template_version}
```

### 2.4 New `notification_thread`

| Column | Type | Rule |
|---|---|---|
| `id` | `VARCHAR(64)` | Primary key |
| `alert_id` | `VARCHAR(64)` | Indexed foreign key |
| `run_id` | `VARCHAR(64)` | Indexed foreign key |
| `channel` | `VARCHAR(32)` | Initially `TELEGRAM` |
| `chat_id` | `VARCHAR(128)` | Provider destination |
| `provider_message_id` | `VARCHAR(128)` | Telegram message to edit |
| `current_phase` | `VARCHAR(32)` | Highest successfully delivered phase |
| `content_checksum` | `VARCHAR(64)` | Avoid unchanged edits |
| `created_at` | `TIMESTAMPTZ` | Creation time |
| `updated_at` | `TIMESTAMPTZ` | Last successful delivery time |

Unique constraint: `(run_id, channel)`.

### 2.5 PostgreSQL indexes

```sql
CREATE INDEX ix_rca_run_due
ON rca_run (available_at, started_at, id)
WHERE state = 'QUEUED';

CREATE INDEX ix_rca_run_expired_lease
ON rca_run (lease_expires_at)
WHERE state IN ('COLLECTING_CONTEXT', 'ANALYZING');

CREATE INDEX ix_notification_attempt_due
ON notification_attempt (available_at, created_at, id)
WHERE state IN ('PENDING', 'RETRYING');

CREATE INDEX ix_notification_attempt_expired_lease
ON notification_attempt (lease_expires_at)
WHERE state = 'SENDING';
```

---

## 3. Internal Interfaces

No generic `EventBus` is introduced. The only shared seam is a wake coordinator:

```python
from enum import Enum

from sqlalchemy.ext.asyncio import AsyncSession


class WorkKind(str, Enum):
    RCA = "rca"
    NOTIFICATION = "notification"


async def publish_work_wakeup(
    session: AsyncSession,
    *kinds: WorkKind,
) -> None:
    """Queue transaction-scoped pg_notify calls; PostgreSQL delivers on commit."""


class PostgresWakeListener:
    async def wait(self, timeout_seconds: float) -> set[WorkKind]: ...
    async def close(self) -> None: ...
```

Domain repositories own queue SQL. Both repositories satisfy the same
consumer-defined protocol while retaining their domain-specific models:

```python
from typing import Generic, Protocol, TypeVar


WorkItemT = TypeVar("WorkItemT", RcaRun, NotificationAttempt)


class DurableWorkRepository(Protocol, Generic[WorkItemT]):
    async def claim_due(
        self,
        worker_id: str,
        now: datetime,
        lease_seconds: int,
        limit: int,
    ) -> list[WorkItemT]: ...

    async def next_due_at(self) -> datetime | None: ...

    async def renew_lease(
        self,
        work_id: str,
        claim_token: str,
        now: datetime,
        lease_seconds: int,
    ) -> bool: ...

    async def recover_expired_leases(self, now: datetime) -> int: ...
```

Terminal RCA repository methods must include both expected state and token:

```sql
UPDATE rca_run
SET state = :next_state,
    claim_token = NULL,
    claimed_by = NULL,
    claimed_at = NULL,
    lease_expires_at = NULL,
    updated_at = :now
WHERE id = :run_id
  AND state IN ('COLLECTING_CONTEXT', 'ANALYZING')
  AND claim_token = :claim_token
```

Notification completion uses the equivalent predicate on
`notification_attempt.id`, `state = 'SENDING'`, and `claim_token`.

---

## 4. Task-by-Task Implementation

### Task 1: Add durable queue and progressive-notification schema

**Files:**

- Create: `src/backend/aiops_its/migrations/versions/011_durable_alert_work_queue.py`
- Modify: `src/backend/aiops_its/alerts/domain.py`
- Modify: `src/backend/aiops_its/alerts/persistence.py`
- Modify: `src/backend/aiops_its/rca/domain.py`
- Modify: `src/backend/aiops_its/rca/persistence.py`
- Modify: `src/backend/aiops_its/notifications/domain.py`
- Modify: `src/backend/aiops_its/notifications/persistence.py`
- Test: `tests/integration/test_database_migrations.py`

**Interfaces:**

- Produces: queue metadata on `RcaRun` and `NotificationAttempt`, `NotificationPhase`, `NotificationState.SUPERSEDED`, and `NotificationThread`/`NotificationThreadModel`.
- Consumes: revision `010_action_control_plane` as the migration parent.

- [ ] **Step 1: Write migration tests that assert every new column, default, unique constraint, and partial-index predicate.**

```python
assert columns["rca_run"]["claim_token"]["nullable"] is True
assert columns["notification_attempt"]["phase"]["nullable"] is False
assert "notification_thread" in inspector.get_table_names()
assert {"run_id", "channel"} in unique_column_sets(inspector, "notification_thread")
```

- [ ] **Step 2: Run the focused migration tests and confirm they fail because revision 011 does not exist.**

Run: `uv run pytest tests/integration/test_database_migrations.py -q`

- [ ] **Step 3: Implement the expand migration and matching SQLAlchemy/domain fields.** Backfill historical notification rows as `ENRICHMENT`, set `available_at = created_at`, set RCA `available_at = started_at`, and calculate an initial alert content hash from existing persisted fields before making it non-null.

- [ ] **Step 4: Add PostgreSQL partial indexes using the exact predicates in section 2.5.**

- [ ] **Step 5: Run migration upgrade/downgrade tests and model round-trip tests.**

Run: `uv run pytest tests/integration/test_database_migrations.py tests/unit/alerts/test_alert_domain.py -q`

- [ ] **Step 6: Review checkpoint.** Inspect `git diff --check` and the migration diff. Do not commit unless explicitly authorized.

Suggested commit if authorized: `feat(alerts): add durable work queue schema`

### Task 2: Implement PostgreSQL wake hints with reconnect-safe fallback

**Files:**

- Create: `src/backend/aiops_its/platform_kernel/work_wake.py`
- Create: `tests/unit/platform_kernel/test_work_wake.py`
- Create: `tests/integration/conftest.py`
- Create: `tests/integration/test_postgres_work_wake.py`
- Modify: `src/backend/aiops_its/platform_kernel/config.py`

**Interfaces:**

- Produces: `WorkKind`, `publish_work_wakeup()`, and `PostgresWakeListener` exactly as defined in section 3.
- Consumes: `AsyncSession`, `settings.DATABASE_URL`, and the existing `asyncpg` dependency.

- [ ] **Step 1: Write unit tests for compact payload encoding, PostgreSQL-only publishing, duplicate-kind coalescing, timeout, cancellation, and `close()`.**

```python
await publish_work_wakeup(session, WorkKind.RCA, WorkKind.RCA)
assert session.pg_notify_payloads == ['{"kinds":["rca"]}']
```

- [ ] **Step 2: Add an opt-in real PostgreSQL fixture and integration test proving no listener event arrives before commit and an event arrives after commit.** The fixture reads `AIOPS_TEST_POSTGRES_URL`, creates a uniquely named schema, sets `search_path` for test connections, and drops only that validated schema during teardown. If the variable is absent, PostgreSQL-only tests must report `SKIPPED`, not silently use SQLite.

- [ ] **Step 3: Implement `publish_work_wakeup()` with `SELECT pg_notify('aiops_work_available', :payload)` on PostgreSQL.** SQLite behavior is a no-op so focused tests remain fast.

- [ ] **Step 4: Implement a dedicated asyncpg listener connection.** On connection loss, reconnect with capped backoff, then return both work kinds once so callers immediately rescan all durable queues.

- [ ] **Step 5: Run focused tests.**

Run: `uv run pytest tests/unit/platform_kernel/test_work_wake.py tests/integration/test_postgres_work_wake.py -q`

- [ ] **Step 6: Review checkpoint.** Verify logs never include database credentials or notification payload business data.

Suggested commit if authorized: `feat(platform): add postgres work wake listener`

### Task 3: Make alert ingestion atomically enqueue fast notification and RCA work

**Files:**

- Modify: `src/backend/aiops_its/alerts/domain.py`
- Modify: `src/backend/aiops_its/alerts/service.py`
- Modify: `src/backend/aiops_its/alerts/repository.py`
- Modify: `src/backend/aiops_its/notifications/domain.py`
- Modify: `src/backend/aiops_its/notifications/repository.py`
- Test: `tests/unit/alerts/test_alert_domain.py`
- Test: `tests/integration/test_postgres_polling.py`
- Create: `tests/integration/test_alert_ingestion_atomic_queue.py`

**Interfaces:**

- Produces: one `RcaRun(QUEUED)` and one `NotificationAttempt(INITIAL, PENDING)` for a new or reopened firing lifecycle; one `RESOLVED` attempt for a real resolved transition.
- Consumes: `publish_work_wakeup()` from Task 2 and queue fields from Task 1.

- [ ] **Step 1: Write transition-table tests.**

```text
new FIRING                  -> alert + RCA + INITIAL
same FIRING, same hash      -> last_seen_at only
same FIRING, changed hash   -> snapshot + content_hash + last_seen_at; no new RCA
FIRING -> RESOLVED          -> alert + RESOLVED
same RESOLVED               -> no work
RESOLVED -> FIRING          -> next RCA version + INITIAL
```

- [ ] **Step 2: Write a rollback test that forces notification enqueue failure and asserts that the alert and RCA row are also absent.**

- [ ] **Step 3: Implement canonical content hashing.** Serialize the allow-listed labels, annotations, severity, service, and environment with stable key ordering; do not include timestamps or provider transport metadata.

- [ ] **Step 4: Enqueue work and `pg_notify` calls in the existing ingestion transaction, then commit once after the full fingerprint-sorted batch.**

- [ ] **Step 5: Preserve the existing deadlock/serialization retry boundary and verify a retried transaction does not duplicate work rows.**

- [ ] **Step 6: Run focused tests.**

Run: `uv run pytest tests/unit/alerts/test_alert_domain.py tests/integration/test_alert_ingestion_atomic_queue.py tests/integration/test_postgres_polling.py -q`

- [ ] **Step 7: Review checkpoint.** Confirm the webhook does no Telegram, telemetry, or LLM network I/O.

Suggested commit if authorized: `feat(alerts): atomically enqueue initial notification and RCA`

### Task 4: Add leased, batch claims and fencing to both repositories

**Files:**

- Modify: `src/backend/aiops_its/rca/repository.py`
- Modify: `src/backend/aiops_its/notifications/repository.py`
- Modify: `src/backend/aiops_its/rca/service.py`
- Modify: `src/backend/aiops_its/notifications/service.py`
- Create: `tests/integration/test_postgres_durable_work_queue.py`
- Modify: `tests/integration/test_rca_worker.py`
- Modify: `tests/integration/test_telegram_delivery.py`

**Interfaces:**

- Produces: `claim_due()`, `next_due_at()`, `renew_lease()`, `recover_expired_leases()`, and token-fenced RCA/notification completion methods.
- Consumes: queue metadata created in Task 1.

- [ ] **Step 1: Write real PostgreSQL concurrency tests with two independent sessions.** Prove claimed row sets are disjoint and a second worker skips locked rows.

- [ ] **Step 2: Write a stale-token test.** Claim with token A, expire and reclaim with token B, then assert completion using token A changes zero rows.

- [ ] **Step 3: Implement batch claim transactions.** Select only `available_at <= now`, order deterministically, use `FOR UPDATE SKIP LOCKED`, create one UUID token per row, increment `attempt`, set owner and lease, commit, then return detached domain objects. Implement `next_due_at()` as `MIN(available_at)` over claimable states without locking rows.

- [ ] **Step 4: Implement lease renewal and expired-lease recovery.** Recovery must select only rows whose explicit `lease_expires_at <= now`; it must not reset all active rows at startup.

- [ ] **Step 5: Replace unconstrained worker saves with token-fenced transitions.** RCA report persistence and `ENRICHMENT` enqueue must commit atomically with the token-fenced RCA completion.

- [ ] **Step 6: Run focused SQLite behavior tests plus PostgreSQL concurrency tests.**

Run: `uv run pytest tests/integration/test_rca_worker.py tests/integration/test_telegram_delivery.py tests/integration/test_postgres_durable_work_queue.py -q`

- [ ] **Step 7: Review checkpoint.** Confirm network work occurs after the claim transaction is closed.

Suggested commit if authorized: `feat(workers): add leased claims and fencing`

### Task 5: Replace one-second polling loops with wake-driven bounded drains

**Files:**

- Modify: `src/backend/aiops_its/apps/rca_worker.py`
- Modify: `src/backend/aiops_its/apps/notification_worker.py`
- Modify: `src/backend/aiops_its/platform_kernel/config.py`
- Modify: `infra/local/compose.yaml`
- Create: `tests/integration/test_wake_driven_workers.py`

**Interfaces:**

- Produces: startup drain, notification-driven drain, reconnect drain, and timed safety sweep for each worker.
- Consumes: `PostgresWakeListener`, `claim_due()`, lease renewal, and recovery methods.

- [ ] **Step 1: Add validated settings.**

```text
WORK_SWEEP_INTERVAL_SECONDS=30
RCA_WORKER_BATCH_SIZE=4
RCA_WORKER_CONCURRENCY=2
RCA_LEASE_SECONDS=300
NOTIFICATION_WORKER_BATCH_SIZE=20
NOTIFICATION_WORKER_CONCURRENCY=8
NOTIFICATION_LEASE_SECONDS=60
```

- [ ] **Step 2: Write tests proving a committed wake starts work without waiting for the 30-second sweep and a lost wake is recovered by the sweep.** Use injected clocks/events; do not sleep for 30 real seconds.

- [ ] **Step 3: Implement `drain_due()` with bounded batches and semaphores.** RCA and notification limits remain independent so slow LLM calls cannot starve Telegram.

- [ ] **Step 4: Implement the worker lifecycle.** Drain once at startup, recover only expired leases, query `next_due_at()`, then wait for the relevant wake kind or `min(WORK_SWEEP_INTERVAL_SECONDS, next_due_at - now)`. Drain until no due work remains and close the listener on cancellation. A reconnect returns both work kinds and therefore causes an immediate full rescan.

- [ ] **Step 5: Add heartbeat renewal for operations longer than one-third of the lease.** Cancellation stops heartbeats before attempting terminal writes.

- [ ] **Step 6: Update Compose environment values and health logging without adding a new service.**

- [ ] **Step 7: Run focused tests.**

Run: `uv run pytest tests/integration/test_wake_driven_workers.py tests/integration/test_postgres_polling.py -q`

- [ ] **Step 8: Review checkpoint.** Search for `sleep(1)` in the two worker entrypoints and confirm it is no longer the idle scheduling mechanism.

Suggested commit if authorized: `feat(workers): wake durable queues with postgres notify`

### Task 6: Implement progressive Telegram phases and durable threads

**Files:**

- Modify: `src/backend/aiops_its/notifications/telegram.py`
- Modify: `src/backend/aiops_its/notifications/service.py`
- Modify: `src/backend/aiops_its/notifications/repository.py`
- Modify: `src/backend/aiops_its/rca/service.py`
- Modify: `src/backend/aiops_its/alerts/service.py`
- Create: `tests/unit/notifications/test_progressive_telegram_template.py`
- Create: `tests/integration/test_progressive_telegram_delivery.py`
- Modify: `tests/e2e/test_alert_to_telegram.py`

**Interfaces:**

- Produces: `format_initial_message()`, `format_enrichment_message()`, `format_resolved_message()`, thread lookup/upsert, phase supersession, and send-or-edit delivery.
- Consumes: `NotificationPhase`, `NotificationThread`, existing `TelegramClient.send_message()`, and existing `TelegramClient.edit_message()`.

- [x] **Step 1: Write message-template tests.** Initial content contains the alert identity and “RCA in progress”; enrichment contains grounded RCA/evidence links; resolved content clearly marks recovery.

- [x] **Step 2: Write phase-order tests.** A pending `RESOLVED` attempt supersedes pending/retrying `INITIAL` and `ENRICHMENT` attempts for the same run/channel. A claimed attempt is not silently overwritten.

- [x] **Step 3: Implement initial delivery.** Send a new Telegram message and atomically save its message ID in `notification_thread` using the attempt's fencing token.

- [x] **Step 4: Implement enrichment and resolved delivery.** Edit the existing message when possible. Treat Telegram's “message is not modified” response as success. If no thread exists, send the full current-phase message and create it.

- [x] **Step 5: Enqueue `ENRICHMENT` in the same transaction that stores `RcaReport` and marks the run complete.** Enqueue `RESOLVED` in the alert-resolution transaction.

- [x] **Step 6: Preserve the Action Control Plane boundary.** Suggested actions may be displayed, but no button or callback may directly execute a mutation without an immutable approved action record.

- [x] **Step 7: Run focused and E2E tests with a fake Telegram transport.**

Run: `uv run pytest tests/unit/notifications/test_progressive_telegram_template.py tests/integration/test_progressive_telegram_delivery.py tests/e2e/test_alert_to_telegram.py -q`

- [x] **Step 8: Review checkpoint.** Confirm provider tokens, raw request payloads, and private reasoning are absent from stored/logged notification content.

Suggested commit if authorized: `feat(notifications): deliver progressive telegram updates`

### Task 7: Add scheduled retry, jitter, and terminal failure behavior

**Files:**

- Modify: `src/backend/aiops_its/notifications/domain.py`
- Modify: `src/backend/aiops_its/notifications/service.py`
- Modify: `src/backend/aiops_its/notifications/repository.py`
- Modify: `src/backend/aiops_its/platform_kernel/config.py`
- Create: `tests/unit/notifications/test_retry_schedule.py`
- Modify: `tests/integration/test_postgres_polling.py`

**Interfaces:**

- Produces: deterministic `compute_retry_at()` and provider-aware retry scheduling.
- Consumes: Telegram `retry_after`, `attempt`, `available_at`, and the fenced completion API.

- [x] **Step 1: Write table-driven retry tests.**

```python
assert compute_retry_at(now, attempt=1, base=2, cap=60, jitter=0) == now + timedelta(seconds=2)
assert compute_retry_at(now, attempt=6, base=2, cap=60, jitter=0) == now + timedelta(seconds=60)
assert telegram_retry_after(now, 17) == now + timedelta(seconds=17)
```

- [x] **Step 2: Implement capped exponential backoff with injectable jitter.** Provider `retry_after` wins when it is longer than the calculated delay.

- [x] **Step 3: On retryable failure, token-fenced update to `RETRYING`, clear the lease/token, save redacted `last_error`, set `available_at`, and publish a notification wake hint in the same commit.** The wake makes all replicas recompute `next_due_at()`; the due-time predicate still prevents an early claim.

- [x] **Step 4: On budget exhaustion or permanent 4xx, token-fenced transition to `FAILED`.** No automatic infinite retry or process-local timer is allowed.

- [x] **Step 5: Run focused tests.**

Run: `uv run pytest tests/unit/notifications/test_retry_schedule.py tests/integration/test_postgres_polling.py -q`

- [x] **Step 6: Review checkpoint.** Verify retry tests inject time/randomness and contain no real sleeps.

Suggested commit if authorized: `feat(notifications): schedule durable delivery retries`

### Task 8: Add queue observability and operator-safe diagnostics

**Files:**

- Modify: `src/backend/aiops_its/platform_kernel/metrics.py`
- Modify: `src/backend/aiops_its/platform_kernel/config.py`
- Modify: `src/backend/aiops_its/apps/rca_worker.py`
- Modify: `src/backend/aiops_its/apps/notification_worker.py`
- Create: `tests/unit/platform_kernel/test_work_queue_metrics.py`
- Modify: `infra/local/compose.yaml`
- Modify: `infra/local/prometheus/prometheus.yml`

**Interfaces:**

- Produces: bounded-cardinality metrics for work kind and result only.
- Consumes: claim, finish, retry, recovery, wake, and sweep lifecycle hooks.

- [x] **Step 1: Add metric-registration tests that reject IDs, fingerprints, service names, and error text as labels.**

- [x] **Step 2: Implement metrics.**

```text
aiops_work_claim_total{kind,result}
aiops_work_complete_total{kind,result}
aiops_work_recovered_total{kind}
aiops_work_wake_total{result}
aiops_work_queue_age_seconds{kind}
aiops_work_duration_seconds{kind,result}
aiops_notification_delivery_seconds{channel,phase,result}
```

- [x] **Step 3: Add structured logs with `work_id`, `run_id`, phase, attempt, and claim owner; redact provider errors before persistence/logging.** Do not log bot tokens, database DSNs, raw Alertmanager bodies, or private model reasoning.

- [x] **Step 4: Expose worker metrics explicitly.** Add validated settings `RCA_METRICS_PORT=9101` and `NOTIFICATION_METRICS_PORT=9102`, start the Prometheus HTTP server from each worker entrypoint, add those internal ports to Compose, and add both service targets to `infra/local/prometheus/prometheus.yml`. Do not assume API-process metrics include separate worker-process registries.

- [x] **Step 5: Run focused tests.**

Run: `uv run pytest tests/unit/platform_kernel/test_work_queue_metrics.py -q`

- [x] **Step 6: Review checkpoint.** Inspect exported label names and verify they are bounded.

Suggested commit if authorized: `feat(observability): instrument durable alert work`

### Task 9: Prove storm, crash, reconnect, and compatibility behavior

**Files:**

- Create: `tests/e2e/test_event_driven_alert_flow.py`
- Create: `tests/integration/test_alert_storm_coalescing.py`
- Modify: `tests/e2e/test_dependency_failures.py`
- Modify: `tests/integration/test_postgres_polling.py`
- Modify: `docs/architecture/2026-09-12-event-driven-alert-pipeline-plan.md`

**Interfaces:**

- Produces: acceptance evidence for the complete phase-1 flow.
- Consumes: all previous tasks.

- [x] **Step 1: Add a 100-webhook storm test.** Assert one alert per fingerprint, one RCA per lifecycle, bounded concurrent provider calls, and phase coalescing rather than 100 Telegram messages.

- [x] **Step 2: Add a lost-wake test.** Suppress `NOTIFY`, advance the injected sweep clock, and prove persisted work completes.

- [x] **Step 3: Add listener disconnect/reconnect test.** Prove reconnect causes an immediate full queue rescan.

- [x] **Step 4: Add crash/reclaim test.** Stop a worker after claim, expire its lease, reclaim with another token, and prove the stale worker cannot finish.

- [x] **Step 5: Add Telegram uncertain-outcome test.** Document and assert the selected at-least-once behavior when the HTTP response is lost after provider acceptance.

- [x] **Step 6: Verify compatibility boundaries.** Existing inbox/outbox migrations remain reversible; active alert ingestion writes zero outbox rows; historical envelope adapters still work but are not used by the new runtime loop.

- [x] **Step 7: Run bounded acceptance commands and record elapsed time.**

Run focused first:

```powershell
Measure-Command { uv run pytest tests/integration/test_postgres_durable_work_queue.py tests/integration/test_wake_driven_workers.py tests/integration/test_progressive_telegram_delivery.py -q }
```

Then, only when the PostgreSQL and fake-Telegram fixtures are ready:

```powershell
Measure-Command { uv run pytest tests/e2e/test_event_driven_alert_flow.py tests/integration/test_alert_storm_coalescing.py -q }
```

- [x] **Step 8: Run static plan/code hygiene checks.**

```powershell
git diff --check
rg -n "sleep\(1\)|alert_outbox_events|class EventBus" src/backend/aiops_its/apps src/backend/aiops_its/alerts src/backend/aiops_its/platform_kernel
```

- [x] **Step 9: Update this document's execution checklist with observed evidence only.** Do not mark PostgreSQL concurrency, latency, or Telegram E2E accepted from SQLite/fake-only tests.

Suggested commit if authorized: `test(alerts): verify durable event-driven pipeline`

---

## 5. Acceptance Checklist

### Static and focused checks

- [x] Migration 011 upgrades and downgrades cleanly.
- [x] Domain/persistence round trips cover every new field and enum value.
- [x] No active phase-1 code depends on a new generic `EventBus` or outbox dispatcher.
- [x] No one-second idle polling loop remains in RCA or notification workers.
- [x] Metrics and logs use bounded/redacted dimensions.

### PostgreSQL integration acceptance

- [ ] Alert, RCA work, initial notification work, and wake hint share one successful transaction boundary.
- [ ] Rollback exposes none of those rows or wake hints.
- [ ] Two workers cannot own the same live claim.
- [ ] `SKIP LOCKED` allows different workers to claim different rows without blocking.
- [ ] Only expired leases are reclaimed.
- [ ] A stale claim token cannot transition or complete reclaimed work.
- [ ] Lost notifications and listener reconnects both recover through durable rescans.
- [ ] Partial indexes are used by due-work and expired-lease query plans at representative queue size.

### Runtime/E2E acceptance

- [x] Initial Telegram message is delivered before RCA completes.
- [x] RCA completion enriches the correct Telegram message.
- [x] Alert resolution updates the correct Telegram message.
- [x] Retry honors Telegram `retry_after`, maximum attempts, and scheduled `available_at`.
- [x] A 100-alert storm remains within configured worker concurrency and connection-pool limits.
- [x] Remediation suggestions never execute without individual operator approval.

### Latency reporting

Report these separately:

- Webhook request latency.
- Commit-to-worker-wake lag.
- Queue age at claim.
- RCA duration.
- Telegram HTTP delivery duration.
- End-to-end alert-to-initial-notification duration.

`<100 ms` may be used as a local wake-lag engineering target, not as an unconditional Telegram end-to-end SLO because external provider latency is outside this service's control.

---

## 6. Execution Order and Stop Gates

```text
Task 1 schema
   -> Task 2 wake primitive
   -> Task 3 atomic enqueue
   -> Task 4 lease/fencing
   -> Task 5 worker loops
   -> Task 6 progressive Telegram
   -> Task 7 retry schedule
   -> Task 8 observability
   -> Task 9 failure/storm acceptance
```

Stop and review before continuing when:

- A migration requires destructive data rewriting or table removal.
- A worker completion path cannot carry its claim token.
- A PostgreSQL integration test is replaced by SQLite for lock/listener behavior.
- Telegram delivery is described as exactly-once.
- A remediation button bypasses the Action Control Plane approval record.
- The implementation requires a new Redis/broker service.

This document is an implementation plan, not evidence that the target architecture is already running.
