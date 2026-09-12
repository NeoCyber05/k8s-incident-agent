---
name: consult-runbook
description: >
  Search operator runbooks for a known symptom after telemetry has named the
  service or alert. Use when the operator asks for a procedure, SOP, or
  runbook, or after alerts/metrics already identified a symptom.
---

# Consult runbook

Runbooks are operator evidence, not a substitute for live telemetry.

1. Do not start here for "what is wrong with the system?" — triage telemetry first.
2. Call `search_runbooks` with the alert name and service from observations or the user message.
3. If the result is empty, say no runbook matched. Do not invent SOP steps.
4. If a runbook matches, cite it as guidance and still verify with a live tool before recommending a write.

Never copy credentials or secret-looking fields from a runbook into the answer.
