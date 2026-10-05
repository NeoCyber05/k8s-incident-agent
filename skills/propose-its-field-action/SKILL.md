---
name: propose-its-field-action
description: >
  Propose an approval-gated ITS field action: PoE port reset or reboot of a
  camera/sensor, or a maintenance work order for a field crew (power, cooling,
  fibre, hardware, lens). Use when the operator asks to fix, reset, reboot or
  dispatch someone to an ITS field node. This only creates an approval request.
---

# Propose ITS field action

This playbook never executes a change.

1. Ground the fault first with `locate_its_upstream_failure` on the affected node. No observation ⇒ do not propose.
2. Choose by the suspected root:
   - Root is the device itself (`remote_remediation_applicable` true): `its_reset_poe_port` first; `its_reboot_device` if a reset already failed or PoE draw is normal while the device is down.
   - Root is a cabinet, switch or uplink, or the fault is physical (mains, UPS, fan/overheat, fibre, dirty lens, dead hardware): `its_create_field_work_order` on the root node with category, priority (P1 offline now, P2 degraded or forecast within hours, P3 preventive) and a summary citing observed values and times.
3. Put the evidence in `reason`/`summary`. The tool refuses device actions that cannot help (upstream failure, healthy device); relay the refusal and follow its suggestion instead of retrying.
4. After proposing, tell the operator to review the action card (fingerprint, blast radius) and approve or reject. Stop. Do not claim the device recovered or a crew is on site. Do not repeat the same proposal in this turn.

If the operator has not asked to change or dispatch anything, do not load or follow this playbook.
