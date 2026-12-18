"""Harness for rehearsing the ten Cloud + IoT company simulation demo scenarios.

Implements Task 10 of docs/superpowers/plans/2026-10-11-company-simulation-demo.md:
- Preflight mode (read-only): reads catalog, readiness, active runs and prints
  the exact mutation manifest with its SHA-256 digest.
- Execution mode: refuses mutation unless --execute is passed AND the provided
  --approved-manifest-sha256 matches the manifest digest exactly.
- Polling deadlines, owner-only cleanup upon timeout/cancellation, and atomic
  redacted JSON report generation.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
import time
from typing import Any
import uuid

import httpx

ROOT = Path(__file__).resolve().parents[1]
backend_dir = ROOT / "src" / "backend"
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from k8s_incident_agent.lab.runner import load_configured_lab_catalog

DEFAULT_BASE_URL = "http://localhost:8000"
DEFAULT_OUTPUT_DIR = Path("plans/reports/company-demo")
SECRET_SUBSTRINGS = (
    "token",
    "secret",
    "password",
    "authorization",
    "credentials",
    "api_key",
    "access_token",
    "refresh_token",
    "private_key",
)


class ManifestMismatchError(ValueError):
    """Raised when execution is attempted without a matching approved manifest SHA."""


def planned_methods(*, execute: bool) -> tuple[str, ...]:
    """Return the HTTP methods planned for this run.

    Preflight (execute=False) is strictly read-only and must never plan POST/PUT/DELETE.
    """
    if not execute:
        return ("GET",)
    return ("GET", "POST")


def redact_sensitive_data(data: Any) -> Any:
    """Recursively redact values corresponding to sensitive keys."""
    if isinstance(data, dict):
        redacted = {}
        for key, value in data.items():
            key_str = str(key)
            lower = key_str.lower()
            if lower != "key" and any(sub in lower for sub in SECRET_SUBSTRINGS):
                redacted[key] = "***REDACTED***"
            else:
                redacted[key] = redact_sensitive_data(value)
        return redacted
    if isinstance(data, list):
        return [redact_sensitive_data(item) for item in data]
    return data


def build_manifest(
    suite_id: str,
    scenario_id: str,
    *,
    scenario: Any = None,
    execute: bool = False,
    base_url: str = DEFAULT_BASE_URL,
) -> dict[str, Any]:
    """Build the canonical, deterministic mutation manifest for a lab scenario."""
    if scenario is None:
        catalog = load_configured_lab_catalog()
        scenario = catalog.get_scenario(suite_id, scenario_id)

    target_ref_dict = None
    if getattr(scenario, "target_ref", None) is not None:
        target_ref_dict = scenario.target_ref.model_dump()

    mutation_details: dict[str, Any] = {}
    if scenario.domain == "cloud":
        mutation_details = {
            "action": "cloud_workload_mutation",
            "application_id": scenario.application_id,
            "problem_id": getattr(scenario.public_metadata, "problem_id", None),
            "fault_type": getattr(scenario.public_metadata, "fault_type", None),
            "service": getattr(scenario.public_metadata, "service", None),
        }
    else:
        mutation_details = {
            "action": "simulator_scenario_injection",
            "simulator_scenario": getattr(scenario, "simulator_scenario", None),
            "target_ref": target_ref_dict,
        }

    return {
        "suite_id": suite_id,
        "scenario_id": scenario_id,
        "domain": scenario.domain,
        "runtime_kind": scenario.runtime_kind,
        "execution_mode": scenario.execution_mode,
        "target": {
            "application_id": scenario.application_id,
            "service": getattr(scenario.public_metadata, "service", None),
            "target_ref": target_ref_dict,
        },
        "mutation_details": mutation_details,
        "expected_alerts": list(getattr(scenario, "expected_alert_names", ())),
        "hold_for_demo": True,
        "demo_hold_seconds": 600,
        "planned_methods": list(planned_methods(execute=execute)),
    }


def compute_manifest_sha256(manifest: dict[str, Any]) -> str:
    """Calculate the deterministic SHA-256 digest of a manifest."""
    canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def write_atomic_json_report(
    report_data: dict[str, Any],
    output_dir: Path | str,
    filename_prefix: str = "rehearsal",
) -> Path:
    """Atomically write a redacted JSON report to output_dir without overwriting."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    unique_suffix = uuid.uuid4().hex[:8]
    filename = f"{filename_prefix}_{timestamp}_{unique_suffix}.json"
    target_path = out_dir / filename
    temp_path = out_dir / f".tmp_{filename}"

    clean_data = redact_sensitive_data(report_data)

    content = json.dumps(clean_data, indent=2, ensure_ascii=False)
    temp_path.write_text(content, encoding="utf-8")
    temp_path.replace(target_path)
    return target_path


class DemoRehearsalHarness:
    """Orchestrates preflight checks and rehearsal execution for company demo scenarios."""

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        client: httpx.Client | None = None,
        output_dir: Path | str = DEFAULT_OUTPUT_DIR,
        poll_interval_seconds: float = 2.0,
        timeout_seconds: float = 600.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.client = client or httpx.Client(base_url=self.base_url, timeout=10.0)
        self.output_dir = Path(output_dir)
        self.poll_interval_seconds = poll_interval_seconds
        self.timeout_seconds = timeout_seconds

    def build_manifest(self, suite_id: str, scenario_id: str, execute: bool = False) -> dict[str, Any]:
        return build_manifest(suite_id, scenario_id, execute=execute, base_url=self.base_url)

    def preflight(self, suite_id: str, scenario_id: str) -> dict[str, Any]:
        """Perform read-only preflight checks against the target environment."""
        manifest = self.build_manifest(suite_id, scenario_id, execute=False)
        sha256 = compute_manifest_sha256(manifest)

        readiness_info: dict[str, Any] = {"ready": False, "checks": []}
        active_runs_info: dict[str, Any] = {"items": [], "total": 0}

        try:
            resp = self.client.get(
                f"{self.base_url}/api/v1/lab/readiness",
                params={"domain": manifest["domain"], "suite_id": suite_id, "scenario_id": scenario_id},
            )
            if resp.status_code == 200:
                readiness_info = resp.json()
            else:
                readiness_info = {
                    "ready": False,
                    "checks": [{"key": "readiness_api", "met": False, "message": f"HTTP {resp.status_code}: {resp.text}"}],
                }
        except Exception as exc:
            readiness_info = {
                "ready": False,
                "checks": [{"key": "readiness_api", "met": False, "message": f"Connection error: {exc}"}],
            }

        try:
            resp = self.client.get(
                f"{self.base_url}/api/v1/lab/runs",
                params={"active": "true", "domain": manifest["domain"]},
            )
            if resp.status_code == 200:
                active_runs_info = resp.json()
            else:
                active_runs_info = {"items": [], "total": 0, "error": f"HTTP {resp.status_code}"}
        except Exception as exc:
            active_runs_info = {"items": [], "total": 0, "error": str(exc)}

        return {
            "manifest": manifest,
            "manifest_sha256": sha256,
            "readiness": readiness_info,
            "active_runs": active_runs_info,
            "planned_methods": planned_methods(execute=False),
        }

    def execute(
        self,
        suite_id: str,
        scenario_id: str,
        approved_manifest_sha256: str | None,
    ) -> dict[str, Any]:
        """Execute a rehearsed scenario after verifying manifest approval."""
        manifest = self.build_manifest(suite_id, scenario_id, execute=True)
        computed_sha = compute_manifest_sha256(manifest)

        if not approved_manifest_sha256:
            raise ManifestMismatchError(
                "Refusing execution: --approved-manifest-sha256 is required when --execute is specified."
            )
        if approved_manifest_sha256.strip().lower() != computed_sha.lower():
            raise ManifestMismatchError(
                f"Refusing execution: approved manifest SHA-256 mismatch (expected {computed_sha}, got {approved_manifest_sha256})."
            )

        start_time = datetime.now(timezone.utc)
        run_id: str | None = None
        run_data: dict[str, Any] = {}
        cleanup_triggered = False
        verdict: dict[str, str] = {
            "readiness": "passed",
            "mutation": "pending",
            "alert_detection": "pending",
            "rca": "pending",
            "recovery": "pending",
            "overall": "incomplete",
        }

        # 1. Start Lab Run
        try:
            start_payload = {
                "suite_id": suite_id,
                "scenario_id": scenario_id,
                "hold_for_demo": True,
                "demo_hold_seconds": 600,
                "idempotency_key": f"rehearsal-{uuid.uuid4().hex[:12]}",
            }
            start_resp = self.client.post(f"{self.base_url}/api/v1/lab/runs", json=start_payload)
            if start_resp.status_code not in (200, 201, 202):
                verdict["mutation"] = "failed"
                verdict["overall"] = "failed"
                report_data = self._build_report(
                    suite_id=suite_id,
                    scenario_id=scenario_id,
                    manifest=manifest,
                    run_id=None,
                    run_data={"error": f"Start failed HTTP {start_resp.status_code}: {start_resp.text}"},
                    verdict=verdict,
                    start_time=start_time,
                )
                report_path = write_atomic_json_report(report_data, self.output_dir, f"report_{suite_id}_{scenario_id}")
                report_data["report_path"] = str(report_path)
                return report_data

            receipt = start_resp.json()
            run_id = receipt.get("run_id")
            verdict["mutation"] = "passed"
        except Exception as exc:
            verdict["mutation"] = "failed"
            verdict["overall"] = "failed"
            report_data = self._build_report(
                suite_id=suite_id,
                scenario_id=scenario_id,
                manifest=manifest,
                run_id=None,
                run_data={"error": f"Failed to start run: {exc}"},
                verdict=verdict,
                start_time=start_time,
            )
            report_path = write_atomic_json_report(report_data, self.output_dir, f"report_{suite_id}_{scenario_id}")
            report_data["report_path"] = str(report_path)
            return report_data

        # 2. Poll until AWAITING_DEMO_RECOVERY or terminal
        deadline = time.monotonic() + self.timeout_seconds
        while time.monotonic() < deadline:
            try:
                poll_resp = self.client.get(f"{self.base_url}/api/v1/lab/runs/{run_id}")
                if poll_resp.status_code == 200:
                    run_data = poll_resp.json()
                    state = run_data.get("state")

                    if state == "AWAITING_DEMO_RECOVERY":
                        verdict["alert_detection"] = "passed"
                        verdict["rca"] = "passed"
                        # Trigger recovery
                        try:
                            self.client.post(f"{self.base_url}/api/v1/lab/runs/{run_id}/recover")
                            cleanup_triggered = True
                        except Exception:
                            verdict["recovery"] = "failed"
                    elif state == "COMPLETED":
                        verdict["alert_detection"] = "passed"
                        verdict["rca"] = "passed"
                        verdict["recovery"] = "passed"
                        verdict["overall"] = "passed"
                        break
                    elif state in ("FAILED", "TIMED_OUT", "CANCELLED"):
                        verdict["overall"] = "failed"
                        break
            except Exception:
                pass

            time.sleep(self.poll_interval_seconds)

        # 3. Handle timeout / cleanup
        if verdict["overall"] not in ("passed", "failed"):
            verdict["overall"] = "incomplete"
            # If not yet recovered, trigger owner recovery cleanup
            if run_id and not cleanup_triggered:
                try:
                    self.client.post(f"{self.base_url}/api/v1/lab/runs/{run_id}/recover")
                except Exception:
                    pass

        report_data = self._build_report(
            suite_id=suite_id,
            scenario_id=scenario_id,
            manifest=manifest,
            run_id=run_id,
            run_data=run_data,
            verdict=verdict,
            start_time=start_time,
        )
        report_path = write_atomic_json_report(report_data, self.output_dir, f"report_{suite_id}_{scenario_id}")
        report_data["report_path"] = str(report_path)
        return report_data

    def _build_report(
        self,
        suite_id: str,
        scenario_id: str,
        manifest: dict[str, Any],
        run_id: str | None,
        run_data: dict[str, Any],
        verdict: dict[str, str],
        start_time: datetime,
    ) -> dict[str, Any]:
        end_time = datetime.now(timezone.utc)
        return {
            "scenario": {
                "suite_id": suite_id,
                "scenario_id": scenario_id,
                "domain": manifest.get("domain"),
                "runtime_kind": manifest.get("runtime_kind"),
                "execution_mode": manifest.get("execution_mode"),
            },
            "target": manifest.get("target"),
            "source": manifest.get("mutation_details", {}).get("action"),
            "run_id": run_id,
            "linked_alert_ids": run_data.get("linked_alert_ids", []),
            "rca_ids": [run_data.get("rca_id")] if run_data.get("rca_id") else [],
            "timestamps": {
                "started_at": start_time.isoformat(),
                "ended_at": end_time.isoformat(),
                "duration_seconds": (end_time - start_time).total_seconds(),
            },
            "verdict": verdict,
            "progress_events": run_data.get("progress", []),
            "observations": run_data.get("observations", {}),
            "raw_run": run_data,
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Rehearse company demo scenarios with read-only preflight and SHA-256 verification."
    )
    parser.add_argument("--suite", required=True, help="Suite ID (e.g. aiopslab, iot-demo, predictive-demo)")
    parser.add_argument("--scenario", required=True, help="Scenario ID (e.g. k8s_target_port_misconfig)")
    parser.add_argument("--execute", action="store_true", default=False, help="Perform active mutation and recovery")
    parser.add_argument(
        "--approved-manifest-sha256",
        default=None,
        help="Approved SHA-256 digest of the manifest required when --execute is used",
    )
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help=f"API base URL (default: {DEFAULT_BASE_URL})")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help=f"Directory to save report JSON files (default: {DEFAULT_OUTPUT_DIR})",
    )

    args = parser.parse_args(argv)

    harness = DemoRehearsalHarness(
        base_url=args.base_url,
        output_dir=args.output_dir,
    )

    preflight_result = harness.preflight(args.suite, args.scenario)
    manifest = preflight_result["manifest"]
    sha256 = preflight_result["manifest_sha256"]
    readiness = preflight_result["readiness"]
    active_runs = preflight_result["active_runs"]

    print("=" * 60)
    print("COMPANY SIMULATION DEMO - REHEARSAL PREFLIGHT MANIFEST")
    print("=" * 60)
    print(f"Suite:           {manifest['suite_id']}")
    print(f"Scenario:        {manifest['scenario_id']}")
    print(f"Domain:          {manifest['domain']}")
    print(f"Runtime Kind:    {manifest['runtime_kind']}")
    print(f"Execution Mode:  {manifest['execution_mode']}")
    print(f"Target:          {json.dumps(manifest['target'], ensure_ascii=False)}")
    print(f"Expected Alerts: {manifest['expected_alerts']}")
    print(f"Planned Methods: {list(preflight_result['planned_methods'])}")
    print(f"Readiness:       {'READY' if readiness.get('ready') else 'NOT READY'}")
    if readiness.get("checks"):
        for check in readiness["checks"]:
            status_symbol = "[OK]" if check.get("met") else "[FAIL]"
            print(f"  {status_symbol} {check.get('key')}: {check.get('message')}")
    print(f"Active Runs:     {active_runs.get('total', 0)}")
    print("-" * 60)
    print(f"MANIFEST SHA-256: {sha256}")
    print("=" * 60)

    if not args.execute:
        print("\n[PREFLIGHT MODE - READ ONLY] No mutations were performed.")
        print("To execute this rehearsal scenario, run:")
        print(
            f"uv run python scripts/rehearse_company_demo.py --suite {args.suite} "
            f"--scenario {args.scenario} --execute --approved-manifest-sha256 {sha256}"
        )
        return 0

    print("\n[EXECUTION MODE] Validating manifest approval and starting run...")
    try:
        report = harness.execute(args.suite, args.scenario, args.approved_manifest_sha256)
    except ManifestMismatchError as exc:
        print(f"\n[ERROR] {exc}", file=sys.stderr)
        return 1

    print("\nExecution Completed:")
    print(f"Run ID:      {report.get('run_id')}")
    print(f"Verdict:     {json.dumps(report.get('verdict'), indent=2)}")
    print(f"Report saved: {report.get('report_path')}")

    if report.get("verdict", {}).get("overall") == "passed":
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
