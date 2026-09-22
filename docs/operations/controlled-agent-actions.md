# Controlled Agent Actions

## Purpose

Operators approve immutable, typed actions before a separate worker invokes the credential-bearing runner. The assistant never holds kubeconfig, executor tokens, or a generic shell.

## Identify an action

```http
GET /api/v1/actions/{action_id}
Authorization: Bearer <ACTIONS_OPERATOR_TOKEN>
```

List awaiting items:

```http
GET /api/v1/actions?status=awaiting_approval
Authorization: Bearer <ACTIONS_OPERATOR_TOKEN>
```

The public DTO includes `id`, `fingerprint`, `action_name`, `arguments`, `target_summary`, `risk`, `blast_radius`, `planned_verification`, `rollback_guidance`, and `state`. It must not include `environment`, `execution_mode`, credentials, or kubeconfig.

## Inspect the immutable payload

Compare the UI fingerprint with `fingerprint` on the GET response. Approval is bound to that digest of name, version, target, arguments, and preconditions. If the payload changed, approval returns a conflict (`fingerprint mismatch`).

## Approve, reject, or cancel

```http
POST /api/v1/actions/{action_id}/approve
{"fingerprint": "<displayed-fingerprint>", "reason": "Mitigate confirmed outage"}

POST /api/v1/actions/{action_id}/reject
{"fingerprint": "<displayed-fingerprint>", "reason": "Insufficient evidence"}

POST /api/v1/actions/{action_id}/cancel
{"reason": "Operator aborted"}
```

Reason must be 3–512 characters. A second approval of the same request is rejected (`APPROVAL_REPLAYED` / conflict). Expired requests cannot be approved.

## Observe worker state

`aiops-its-action-worker` claims `approved` requests, re-checks fingerprint and policy, then calls the internal runner at `ACTION_RUNNER_URL`. The runner is not published to the host; it is `expose: ["8020"]` only.

States: `awaiting_approval` → `approved` → `executing` → `verifying` → `succeeded` | `failed` | `inconclusive`.

## Failure codes

| Code | Meaning |
| --- | --- |
| `POLICY_DENIED` | Target or actor scope is not allowlisted |
| `APPROVAL_EXPIRED` | `expires_at` passed before decide/claim |
| `APPROVAL_REPLAYED` | Approval row already exists |
| `PAYLOAD_CHANGED` | Stored arguments no longer match the approved fingerprint |
| `TARGET_CHANGED` | UID / resourceVersion precondition failed |
| `TARGET_NOT_FOUND` | Named object is missing |
| `EXECUTOR_UNAVAILABLE` | Runner unreachable or unauthenticated |
| `EXECUTION_TIMEOUT` | Runner exceeded timeout |
| `EXECUTION_FAILED` | Typed executor rejected or failed the mutation |
| `VERIFICATION_FAILED` | Observed state did not match the plan |
| `VERIFICATION_INCONCLUSIVE` | Mutation ran but evidence was not conclusive |

## Rollback

Rollback is a **new** typed request (often the same action with previous arguments). It needs its own fingerprint and a separate operator approval. Do not reuse the original approval.

## Credentials and classification

- `ACTION_RUNNER_TOKEN` lives only on the runner and worker.
- `ACTIONS_OPERATOR_TOKEN` lives on the API (and operator UI).
- Kubeconfig is mounted read-only into `aiops-its-action-runner` only.
- Public responses and the assistant UI must not show production/lab/local/sandbox/fixture labels.

## Local services

```powershell
docker compose -f infra/local/compose.yaml up -d aiops-its-action-runner aiops-its-action-worker aiops-its-api
powershell -ExecutionPolicy Bypass -File scripts/verify-stack.ps1
```
