---
name: triage-its-field-incident
description: >
  Investigate ITS field-device problems: offline or flapping cameras and
  sensors, cabinet power or UPS loss, overheating, uplink or switch outages,
  degraded video. Use when the operator mentions a camera, sensor, cabinet,
  switch, uplink, intersection (site) or an ITS* alert.
---

# Triage ITS field incident

Topology decides root cause. Never blame a device before checking what it depends on.

## Order

1. `locate_its_upstream_failure` for the node the operator or alert named. Record `suspected_root`, `remote_remediation_applicable` and the blast radius. Cite its TOPOLOGY evidence.
2. `inspect_its_field_state` for the site (or the suspected root and a few affected nodes). Record health, reasons, score and any forecast with its ETA.
3. When it matters *when* or *how often*: `query_its_metric_history` (flapping ⇒ `availability` transitions; drift ⇒ `temperature`, `ups_battery`, `bitrate`) and `query_its_device_events` to order what failed first.
4. For an open incident: `list_its_incidents` / `inspect_its_incident` to see which alerts are root and which are suppressed symptoms.
5. `search_runbooks` with the alert name or fault (e.g. `ITSCabinetPowerFailure`) for the procedure.

## Reporting

- State the root node, the evidence, and how many devices and which sites are affected (from the tool, not estimated).
- Symptoms (devices behind a failed cabinet, switch or uplink) are consequences; say so instead of listing them as separate problems.
- Remediation path: remote device action only when `remote_remediation_applicable` is true; otherwise a field work order. To propose either, follow `propose-its-field-action`.

## Fallback

- `FieldStateUnavailable` ⇒ say live telemetry is unavailable; use `inspect_its_topology` for structure and check `ITSCollectorDown`. Do not guess device state.
- Unknown node ID ⇒ use `inspect_its_field_state` for the site to list valid IDs.
- This playbook changes nothing in the field.
