# ITS predictive alerts: what "24-72h ahead" actually means

This note exists so nobody reads the demo and concludes the system predicts
equipment failure "10 minutes ahead" in real life. The demo simulator
compresses timescales that would unfold over hours or days in the field into
minutes, so the Prometheus rule windows are tuned for a fast demo loop, not
for a production deployment. This doc gives the honest numbers for both, and
explains the full pipeline from rule evaluation to the Telegram message an
operator sees.

## Horizon table

All three rules use `predict_linear()` over a Prometheus rule evaluator — a
short-window linear fit extrapolated forward by a horizon — against the same
thresholds used by the reactive ("already broken") alerts and by
`aiops_its.its.health`'s forecast scoring. Verified against
`infra/local/prometheus/its_rules.yml` (current branch) on 2026-10-04:

| Rule | Demo fit / horizon (simulator compresses days into minutes) | Prod-like fit / horizon | `aiops_its.its.health` forecast kind |
|---|---|---|---|
| `ITSCabinetOverheatPredicted` | `predict_linear(...[3m], 600)` — 3 min fit, 10 min ahead, vs. the 65C critical limit | `[2h]` fit, 24h horizon (per in-file comment) | `overheat` |
| `ITSCabinetUpsExhaustionPredicted` | `predict_linear(...[3m], 600)` — 3 min fit, 10 min ahead, battery ratio reaching 0 | `[30m]` fit, 2h horizon (per in-file comment) | `ups_exhaustion` |
| `ITSCameraLensDegradationPredicted` | `predict_linear(...[15m], 3600)` — 15 min fit, 1h ahead, vs. 60% of commissioned bitrate | Not pinned in the rule file's comments. A comparable prod fit would be a longer window with a smoothing average, e.g. `avg_over_time(...[1h])` sampled over a `[6h]`-`[24h]` fit extrapolated several days ahead — tune against real lens-fouling rates once field data exists; treat the "7 days" figure as a starting estimate, not a verified constant | `lens_degradation` |

Notes on what's actually verified vs. estimated:
- The demo numbers (fit window, horizon, thresholds) are read directly from
  the rule `expr:` blocks and are exact.
- The "prod-like" figures for overheat and UPS exhaustion are taken from
  in-file comments the rule author left next to each `expr:` — they describe
  an intended production tuning, not a currently-deployed one. There is only
  one `its_rules.yml` (used for both demo and any future prod environment);
  switching to the prod-like windows means editing these three `expr:`
  blocks, there is no environment-conditional config today.
- The lens-degradation rule has no prod-like comment in the file. The figure
  above is this doc's estimate, flagged as such, not a value pulled from
  code. Don't treat it as calibrated.
- All three forecast kinds (`overheat`, `ups_exhaustion`, `lens_degradation`)
  exist as the `ForecastKind` literal in
  `src/backend/aiops_its/its/health.py` and are used for the same thresholds
  the rules check, so the Python-side health score and the Prometheus-side
  predictive alert agree on what "about to fail" means.

## Pipeline: from rule evaluation to an operator's phone

1. **Prometheus rule evaluator** (background process, runs every
   `evaluation_interval` — 5s in the local compose stack, see
   `infra/local/prometheus/prometheus.yml`) evaluates the three
   `*Predicted` rules alongside the reactive rules in
   `infra/local/prometheus/its_rules.yml`. No separate scheduler or Python
   polling loop is involved — this is the same evaluator already running
   every other ITS alert.
2. Firing alerts carry `domain="its"` and `predictive="true"` labels and go
   to **Alertmanager**. Its `route` (see
   `infra/local/alertmanager/alertmanager.yml`) matches `domain="its"` and
   groups by `site`/`application_id` with a short `group_wait`/`group_interval`
   (10s/30s) and `repeat_interval: 2m`, so a predictive alert is batched with
   other symptoms from the same site rather than firing a Telegram message
   per metric series. Same-node dedup (e.g. critical overheat suppressing the
   warning-level overheat alert) is an Alertmanager `inhibit_rule`; topology
   (parent cause -> child symptom) inhibition is deliberately left to the
   backend so symptoms still reach the webhook for RCA.
3. Alertmanager calls the **webhook**
   (`POST /api/v1/webhooks/alertmanager`, handled in
   `src/backend/aiops_its/alerts/api.py` /
   `src/backend/aiops_its/alerts/domain.py`), which persists the alert as an
   `AlertRecord`. `is_predictive(alert)` checks the `predictive` label
   (`src/backend/aiops_its/alerts/domain.py:257`) so the predictive flag
   survives into the stored record.
4. The alert is folded into an **ITS incident**
   (`src/backend/aiops_its/its/incident_views.py`): `_is_predictive_name()`
   flags individual roles by alert name (incident views can't always rely on
   the raw label, see the comment at line 41), and the incident as a whole is
   marked `predictive` only when every root-cause role is itself predictive —
   so a predictive alert that escalates into a real outage stops being
   labeled "early warning" once a non-predictive root cause joins it. This
   flag renders as the LiveMap predictive badge (Task B3).
5. **RCA** explains the trend rather than just the breach:
   `ItsTopologyEvidenceProvider` (`src/backend/aiops_its/its/evidence.py`,
   wired into `src/backend/aiops_its/rca/evidence.py`) attaches the
   topology-aware evidence bundle, which includes the same forecast
   (`overheat` / `ups_exhaustion` / `lens_degradation`) computed by
   `aiops_its.its.health` for the affected node, so the RCA narrative cites
   the trend and projected breach time, not just "alert fired."
6. The **Telegram notifier** (`src/backend/aiops_its/notifications/telegram.py`)
   checks `is_predictive()` and prefixes the message with
   `"🟠 CẢNH BÁO SỚM — {alert_name}"` ("early warning") instead of the normal
   incident header, so an operator can tell at a glance this is a forecast,
   not a confirmed outage.

## Why no separate Python prediction worker

The predictive alerts are plain Prometheus recording-rule math
(`predict_linear`), not a model served by a backend worker, by design:

- **Single source of truth for thresholds.** The predictive rules reuse the
  exact same limits as the reactive rules and `aiops_its.its.health`
  (65C critical temp, UPS ratio reaching 0, 60% of commissioned bitrate). A
  separate worker would need to import or duplicate those constants and
  would drift the moment one side changed.
- **No duplicate scheduling.** Prometheus already evaluates every ITS rule
  on a fixed interval. A Python worker polling the same metrics on its own
  cadence would be a second scheduler to keep in sync, double the query load
  against the TSDB, and double the places a predictive check could silently
  stop running.
- **Dedup, grouping and resolve semantics are free from Alertmanager.**
  Alertmanager already handles grouping, repeat intervals, and
  `send_resolved` for every other ITS alert. A bespoke worker would have to
  reimplement "don't re-notify every 5s while the trend persists" and "tell
  Telegram when the forecast is no longer true" from scratch.

The tradeoff this accepts: tuning a threshold means editing PromQL in
`its_rules.yml`, not Python, and the lens-degradation prod-like horizon is
not yet pinned down (see table above) — that's recorded here rather than
silently assumed.
