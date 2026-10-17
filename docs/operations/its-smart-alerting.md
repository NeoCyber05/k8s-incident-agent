# ITS smart alerting: deployment, retention and safe rollout runbook

This is the operator-facing runbook for the its-smart-alerting stack
(design doc `docs/superpowers/specs/2026-10-07-its-smart-alerting-design.md`,
Tasks 1-11). It covers what actually happens when you deploy the optional
worker, how to size/validate storage before enabling weekly/seasonal
monitors, and how to roll back safely. Nothing in this document, and
nothing Task 11 changed, starts a container, migrates data, or flips a
monitor into `alert` mode on your behalf — every step below is something
an operator runs deliberately.

The checked-in ITS Demo profile explicitly enables only the simulator's
`cabinet-thermal-forecast` in alert mode, with a 20-minute fit and 30-minute
horizon. Other monitors remain shadow. See `company-demo.md` for readiness
and rehearsal requirements; this does not activate a real-device rollout.

## Two independent opt-in switches — do not confuse them

There are **two separate** things to turn on, and they are not the same
step:

1. **Deploying the worker container** — the compose profile
   `smart-alerting` (`infra/local/compose.yaml`, service
   `its-smart-alert-worker`). Starting this container means the worker is
   now running, evaluating all configured monitors, and exporting
   decisions on `:9107` (internal-network only, no public port, no query
   endpoint — see `src/backend/aiops_its/detection/smart/exporter.py`'s
   module docstring). Deploying it also means
   `its_smart_alerting_expected` (see below) should be flipped to `1` —
   from that point on, `ITSSmartAlertWorkerDown` actually pages if the
   worker goes down or stalls. **A shadow-mode worker that is deployed is
   not "off"** — it must still report `smart_alert_worker_ready == 1` and
   keep ticking; shadow mode only controls whether its *monitors'* alarms
   are actionable, not whether the process itself is expected to be
   healthy.
2. **Promoting an individual monitor from shadow to alert** — editing
   `config/its_smart_monitors.yaml` and changing one monitor's `mode:
   shadow` to `mode: alert` (Task 1's config schema). This only affects
   whether that one monitor's `smart_monitor_alarm_active` can ever become
   actionable (`owns_action`/paging); it has nothing to do with whether
   the worker container itself is running.

You can deploy the worker (step 1) while every monitor stays in shadow
mode indefinitely — this is the expected steady state for soak/validation.
You should never do step 2 without step 1 already done and soaked, since a
monitor in `alert` mode with no worker running simply never evaluates.

## Inventory before rollout: check what's actually there today

Before changing anything, find out what Prometheus is currently storing,
because `infra/local/compose.yaml`'s `prometheus` service previously had
**no explicit volume mapping** for `/prometheus` at all (container-default
storage, which Docker treats as an anonymous volume). Task 11 adds a named
volume (`prometheus_data:/prometheus`) and `--storage.tsdb.retention.time=28d`,
but this is a *forward* change only.

Run this before touching anything, to see what you have:

```bash
# What volume (if any) is currently backing /prometheus, and how big is it?
docker inspect aiops-its-prometheus --format '{{json .Mounts}}'
docker system df -v | grep -i prometheus   # existing volume size, if one exists
# Actual TSDB bytes used, from inside the running container:
docker exec aiops-its-prometheus du -sh /prometheus
# Free disk space on the host backing Docker's volume storage:
df -h /var/lib/docker   # Linux hosts; adjust for the actual Docker data-root
```

If the output shows an anonymous volume (a long hash-like name, not
`prometheus_data`) or no managed volume at all, there is currently no
durable, named home for this data — it exists only as long as nobody runs
`docker compose down -v` (or removes the container without `--rm`'s
sibling anonymous-volume cleanup disabled).

## Mounting the new named volume does NOT preserve old history

**This is the single most important warning in this document.** Compose's
`prometheus_data:/prometheus` mapping is a *new, empty* named volume the
first time it is created. Docker does not automatically copy an existing
anonymous volume's contents into a newly declared named volume — they are
different volumes. If you `docker compose up -d prometheus` after pulling
this change, and the previous backing store was anonymous or a different
bind path, **Prometheus will start cold with zero history**, not
continue where it left off.

If preserving real historical data genuinely matters (it usually does not
for this dev/pilot stack, since the ITS pipeline is still in shadow-mode
soak), that is an explicit, separate, operator-approved maintenance
procedure — never something to assume happened automatically:

1. Identify the old volume/mount (see Inventory section above).
2. Stop the `prometheus` container (`docker compose stop prometheus`).
3. Copy the old volume's contents into the new named volume, e.g. via a
   throwaway container that mounts both:
   ```bash
   docker run --rm \
     -v <old_volume_or_bind_path>:/from \
     -v prometheus_data:/to \
     alpine sh -c "cp -a /from/. /to/"
   ```
4. Start `prometheus` again and verify (`promtool tsdb analyze` or the
   Prometheus UI's "TSDB Status" page) that old series are queryable.

Do not run this migration as part of a routine rollout. It is a one-time,
deliberate action with its own verification step, and this runbook does
not execute it for you.

## Fresh install means fresh warmup — do not manufacture fake history

A freshly started worker/Prometheus pair has no history. That is correct
and expected, not a bug to fix by backfilling synthetic data:

- Each monitor's `data_status` starts `WARMING_UP` until it has collected
  enough samples to clear `min_coverage_ratio` for its lookback window
  (Task 2/3 series logic, `aiops_its.detection.smart.series`). Seasonal
  monitors (`algorithm: seasonal_robust`, weekly seasonality) need enough
  *weeks* of history to build a baseline, not just enough *minutes*.
- Setting `--storage.tsdb.retention.time=28d` does not retroactively
  create 28 days of data — it only bounds how much *future* data
  Prometheus keeps before dropping the oldest blocks. A worker deployed
  today has, at best, today's data; it will not have 4 weeks of history
  until 4 weeks from now.
- `smart_monitor_data_ready` (exported gauge) being `0` right after a
  fresh deploy is the expected warmup state, not
  `ITSSmartMonitorRawDataDegraded` material — that alert only fires after
  5 minutes sustained (see `infra/local/prometheus/its_smart_rules.yml`),
  and only once `its_smart_alerting_expected == 1`.

## Data/warmup states an operator will see

From `src/backend/aiops_its/detection/smart/models.py`'s `DataStatus` and
the exporter's `smart_monitor_data_ready` gauge:

| State | Meaning | Operator action |
|---|---|---|
| `READY` (`data_ready=1`) | Enough recent, valid samples to evaluate normally. | None. |
| `WARMING_UP` | Not enough history yet for this monitor's lookback window. | Wait; expected right after rollout or after a config/mode change that rebuilds the cache. |
| `STALE` | The underlying collector stopped polling; last-known cache is kept but flagged stale (see `prometheus.py`'s acquisition-status note), never silently presented as fresh. | Check the upstream collector (its-simulator / its-field-gateway), not the smart worker. |
| `INSUFFICIENT_DATA` | Coverage ratio below `min_coverage_ratio` even with cache. | Check for gaps in the source telemetry. |
| `ERROR` | A query/validation failure for this series this tick. | Check worker logs; the previous committed decision is retained, nothing resets without explicit cause. |

## Query budgets (Task 2) — why disk/CPU stays bounded

`aiops_its.detection.smart.series` enforces, per monitor per tick:
`MAX_SERIES_PER_MONITOR=500`, `MAX_BATCH_SIZE=20` entity IDs per query,
`PER_QUERY_TIMEOUT_SECONDS=10.0`, `QUERY_CONCURRENCY=2`, and a
`TOTAL_TICK_BUDGET_SECONDS=45.0` ceiling for the whole tick. These bounds
exist so adding monitors (or entities) cannot turn into an unbounded
Prometheus query storm; a monitor that would exceed them fails loudly
(`SeriesBudgetExceeded`) rather than silently degrading. Keep this in mind
when deciding how many monitors/entities to enable at once — it is a
budget on *query* load, not on storage.

## Credential protection (Task 5)

`aiops_its.its.gateway.rtsp_latency` never places a camera credential in a
URL, a log line, or any returned field/exception text — it authenticates
only via the `Authorization` HTTP header (Basic/Digest), which is never
echoed back anywhere observable. This is different from `rtsp_probe.py`'s
ffprobe path, which must embed the credential in an `rtsp://` URL for
ffmpeg and therefore has an explicit `redact()` step. If you add new
probes or exporters around this worker, follow the same rule: anything
that must embed a credential in a string needs an explicit redaction path;
anything that doesn't should not be given the credential in the first
place.

## Retirement / disposition semantics (Task 6) — what rollback must respect

An alarm whose monitor config/mode changes (or whose monitor/entity is
disabled) while unresolved does not silently vanish or silently resolve.
It becomes `RETIRED_UNVERIFIED` (`aiops_its.detection.smart.lifecycle`) and
**stays** retired until either:

- a fresh, verified-normal observation arrives under the *same* recorded
  mode/config_version, or
- an operator explicitly calls `dispose_retired` (Task 7's DB-backed
  disposition action) to record the disposition.

Nothing in the state machine auto-resolves a forgotten
`RETIRED_UNVERIFIED` alarm — that is deliberate, so a config change can
never quietly erase an unresolved alarm's existence. This matters directly
for rollback (next section): disabling `alert` mode on a monitor while it
has an active alarm retires that alarm; it does not clear it. Check for,
and explicitly dispose, any `RETIRED_UNVERIFIED` rows before considering a
rollback complete.

## Storage capacity estimate — measure, don't guess

Do not size storage off the 60-second monitor *evaluation* cadence. Disk
usage is driven by the **raw Prometheus scrape interval** of whichever job
is actually being stored — `infra/local/prometheus/prometheus.yml`'s
`global.scrape_interval` is `5s`, and the new `its-smart-alerting` job
inherits a `5s` scrape_interval too (see the job's `scrape_interval: 5s`).
A monitor's 60s evaluation tick only changes how often the worker commits
a *new decision*; Prometheus still samples whatever series exist (e.g.
`smart_monitor_evaluation_timestamp_seconds`, the numeric detail gauges)
every 5s by default, which is 12x more samples/day than a naive "60s
cadence" estimate would suggest.

How to actually measure, instead of asserting a number:

1. After the worker has run for at least a few hours, check real bytes
   used per series/block:
   ```bash
   docker exec aiops-its-prometheus promtool tsdb analyze /prometheus
   ```
   (or use the Prometheus UI's "TSDB Status" page, which reports head
   cardinality and bytes-per-sample directly from the running instance.)
2. Extrapolate from the measured bytes/sample/series rate to the desired
   retention window (28 days here), not from a textbook Prometheus
   bytes-per-sample constant — actual compression ratio depends on your
   real label cardinality and churn.
3. Compare the extrapolated 28-day estimate against free disk space
   (`df -h` on the Docker data-root, as in the Inventory section).
4. **Gate weekly/seasonal monitor activation on this check.** A seasonal
   monitor (`algorithm: seasonal_robust`) needs real wall-clock weeks of
   retained history before its baseline is trustworthy — if the disk
   budget can't hold that many weeks at the measured ingestion rate,
   either reduce retention expectations, reduce the monitor's instrumented
   cardinality, or hold off enabling it rather than quietly truncating
   history mid-soak.

## Shadow-to-alert promotion procedure

Once a monitor has soaked long enough in shadow mode to trust its
evidence (operator judgment — this runbook does not define a soak
duration; that is a product/ops decision informed by the data above):

1. Confirm the worker container (compose profile `smart-alerting`) has
   been running continuously and `smart_alert_worker_ready == 1` /
   `its_smart_alerting_expected == 1` for the soak period — a worker that
   was down for stretches did not actually observe that period.
2. Confirm the monitor's `data_status` has been `READY` (not
   `WARMING_UP`/`STALE`/`INSUFFICIENT_DATA`) for a representative sample
   of the soak window.
3. Edit `config/its_smart_monitors.yaml`: change that one monitor's
   `mode: shadow` to `mode: alert`. Do not bulk-flip every monitor at
   once — promote one at a time so a bad promotion is easy to isolate and
   revert.
4. Restart/reload the worker so it picks up the new `config_version`
   (a config change bumps `config_version`, which is part of the alarm's
   identity/retirement logic in Task 6).
5. Watch `smart_monitor_owns_thermal_action` (for the cabinet-thermal
   monitor specifically) and the corresponding
   `ITSCabinetOverheatPredicted` ownership-suppression behavior in
   `infra/local/prometheus/its_rules.yml` — once this monitor owns a
   cabinet's thermal-action decisions, the older `predict_linear`-based
   rule stands down for that cabinet (see that rule's in-file comment).
   Confirm you actually see ownership take effect before relying on it.

## Rollback procedure

Rolling back is the reverse order of promotion, and is deliberately more
cautious than a bare config edit:

1. **Per-monitor rollback first**: edit `config/its_smart_monitors.yaml`
   and flip the affected monitor(s) back to `mode: shadow`. This does not
   silently clean up an unresolved alarm — if the monitor has an active
   alarm when you do this, it becomes `RETIRED_UNVERIFIED` (Task 6). Check
   for any such retired rows and explicitly dispose of them
   (`dispose_retired`) as a conscious operator decision; do not leave them
   dangling and assume they'll resolve themselves.
2. **Confirm old ownership is actually restored** before touching the
   expectation flag. For the cabinet-thermal case specifically: verify
   `smart_monitor_owns_thermal_action{monitor_id="cabinet-thermal-forecast"}`
   has actually gone to `0`/absent for the affected cabinets, and that
   `ITSCabinetOverheatPredicted` in `its_rules.yml` is evaluating that
   cabinet again (its `unless` clause only stands down while ownership is
   recent — `last_over_time(...[3m])` — so this self-heals within a few
   minutes, but confirm it rather than assuming).
3. **Only after** ownership is confirmed restored, flip
   `its_smart_alerting_expected` in
   `infra/local/prometheus/its_smart_rules.yml` back toward `0` (the
   shipped default) if you are also removing the worker deployment
   entirely. Doing this step before step 2 creates a blind-spot window
   where neither the old reactive rule nor the smart monitor is confirmed
   to own the cabinet's thermal paging.
4. **Safety/offline rules stay fully active throughout.** None of the
   above touches `ITSCabinetOverheating`/`ITSCabinetOverheatingCritical`
   in `its_rules.yml` — those are hard-threshold safety rules, never
   gated by ownership or by `its_smart_alerting_expected`, by design.
5. **Only then** stop the optional worker container:
   `docker compose --profile smart-alerting stop its-smart-alert-worker`
   (or `down` if you also want the container removed — the named
   `prometheus_data` volume is untouched by either).
6. **Never** drop Task 7's smart-alerting Postgres tables
   (`alembic downgrade` past migration `022_smart_alerting`) as part of a
   routine rollback. That is a destructive schema change and is out of
   scope for disabling alerting — disabling via config + stopping the
   container is reversible; dropping tables is not.

## What Task 11 validated, and what it did not

- `docker compose -f infra/local/compose.yaml config --quiet` passes —
  the YAML is syntactically valid and the new service/volume/scrape-job
  wiring resolves.
- `promtool test rules` passes for the existing
  `tests/its_rules_test.yml`, `tests/its_smart_rules_test.yml`, and
  `tests/its_smart_rules_health_on_test.yml` fixtures (unchanged by Task
  11 — Task 9 already covered the ownership-suppression and
  expectation-rule-on paths; see those files' own comments).
- `tests/unit/detection/smart/test_deployment_contract.py` parses the
  actual compose/prometheus YAML and asserts the opt-in profile, mounts,
  command, scrape job, retention flag, and named volume are all present
  and correctly wired.
- **None of this is a live-readiness claim.** No container was started,
  no Prometheus/Postgres instance was actually run against this config,
  and no data was migrated. Confirming the stack runs correctly
  end-to-end against live containers is Task 12's job (a live acceptance
  harness), not this one.
