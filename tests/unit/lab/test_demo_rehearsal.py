"""Unit tests for the company simulation demo rehearsal harness.

Covers Task 10 of docs/superpowers/plans/2026-10-11-company-simulation-demo.md:
- Preflight is read-only (planned_methods(execute=False) <= {"GET"})
- Deterministic manifest SHA-256 calculation
- Rejection of mutation when approved SHA mismatches or is missing
- Timeout triggers cleanup / recovery
- Atomic report writing with redaction of secrets and non-overwriting filenames
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest

from scripts.rehearse_company_demo import (
    DemoRehearsalHarness,
    ManifestMismatchError,
    build_manifest,
    compute_manifest_sha256,
    main,
    planned_methods,
    redact_sensitive_data,
    write_atomic_json_report,
)


def test_preflight_is_read_only() -> None:
    """Preflight mode must only plan read-only methods."""
    methods = planned_methods(execute=False)
    assert set(methods) <= {"GET"}
    assert "POST" not in methods


def test_execute_planned_methods_include_post() -> None:
    """Execution mode must include POST mutation / lifecycle methods."""
    methods = planned_methods(execute=True)
    assert "POST" in methods
    assert "GET" in methods


def test_manifest_sha256_deterministic() -> None:
    """Manifest SHA-256 must be deterministic and sensitive to changes."""
    manifest_a = {
        "suite_id": "aiopslab",
        "scenario_id": "k8s_target_port_misconfig",
        "domain": "cloud",
        "runtime_kind": "aiopslab",
        "target": {"application_id": "social-network"},
        "hold_for_demo": True,
        "demo_hold_seconds": 600,
    }
    manifest_b = dict(manifest_a)

    sha_a = compute_manifest_sha256(manifest_a)
    sha_b = compute_manifest_sha256(manifest_b)
    assert sha_a == sha_b
    assert len(sha_a) == 64

    # Any modification changes the hash
    manifest_c = dict(manifest_a, demo_hold_seconds=900)
    assert compute_manifest_sha256(manifest_c) != sha_a


def test_execute_rejected_when_approved_sha_missing() -> None:
    """Execution without approved manifest SHA must be rejected immediately."""
    harness = DemoRehearsalHarness(base_url="http://localhost:8000")
    with pytest.raises(ManifestMismatchError, match="--approved-manifest-sha256 is required"):
        harness.execute("aiopslab", "k8s_target_port_misconfig", approved_manifest_sha256=None)


def test_execute_rejected_when_approved_sha_mismatched() -> None:
    """Execution with mismatched SHA must be rejected without making mutating calls."""
    transport = httpx.MockTransport(lambda req: httpx.Response(500, json={"error": "should not be called"}))
    client = httpx.Client(transport=transport)
    harness = DemoRehearsalHarness(base_url="http://localhost:8000", client=client)

    wrong_sha = "0000000000000000000000000000000000000000000000000000000000000000"
    with pytest.raises(ManifestMismatchError, match="mismatch"):
        harness.execute("aiopslab", "k8s_target_port_misconfig", approved_manifest_sha256=wrong_sha)


def test_execute_success_flow_with_recovery(tmp_path: Path) -> None:
    """Successful run polls until AWAITING_DEMO_RECOVERY, triggers recover, and writes report."""
    run_id = "test-run-001"
    calls: list[str] = []

    def handle_request(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url.path}")
        if request.method == "GET" and request.url.path == "/api/v1/lab/readiness":
            return httpx.Response(200, json={"ready": True, "checks": [{"key": "ok", "met": True, "message": "ready"}]})
        if request.method == "GET" and request.url.path == "/api/v1/lab/runs":
            return httpx.Response(200, json={"items": [], "total": 0})
        if request.method == "POST" and request.url.path == "/api/v1/lab/runs":
            return httpx.Response(202, json={"run_id": run_id, "state": "PENDING"})
        if request.method == "GET" and request.url.path == f"/api/v1/lab/runs/{run_id}":
            # If recover has been called, return COMPLETED, else AWAITING_DEMO_RECOVERY
            if f"POST /api/v1/lab/runs/{run_id}/recover" in calls:
                return httpx.Response(200, json={
                    "run_id": run_id,
                    "state": "COMPLETED",
                    "linked_alert_ids": ["alert-1"],
                    "progress": [{"key": "resolved", "status": "observed"}],
                })
            return httpx.Response(200, json={
                "run_id": run_id,
                "state": "AWAITING_DEMO_RECOVERY",
                "linked_alert_ids": ["alert-1"],
                "progress": [{"key": "alert_detected", "status": "observed"}],
            })
        if request.method == "POST" and request.url.path == f"/api/v1/lab/runs/{run_id}/recover":
            return httpx.Response(202, json={"run_id": run_id, "state": "RECOVERING"})
        return httpx.Response(404, json={"detail": "not found"})

    client = httpx.Client(transport=httpx.MockTransport(handle_request))
    harness = DemoRehearsalHarness(
        base_url="http://localhost:8000",
        client=client,
        output_dir=tmp_path,
        poll_interval_seconds=0.01,
        timeout_seconds=5.0,
    )

    manifest = harness.build_manifest("aiopslab", "k8s_target_port_misconfig", execute=True)
    valid_sha = compute_manifest_sha256(manifest)

    report = harness.execute("aiopslab", "k8s_target_port_misconfig", approved_manifest_sha256=valid_sha)

    assert report["run_id"] == run_id
    assert report["verdict"]["overall"] == "passed"
    assert f"POST /api/v1/lab/runs/{run_id}/recover" in calls
    assert Path(report["report_path"]).exists()


def test_timeout_triggers_cleanup_recovery(tmp_path: Path) -> None:
    """Timeout during observation must trigger owner cleanup recovery."""
    run_id = "test-run-timeout"
    calls: list[str] = []

    def handle_request(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url.path}")
        if request.method == "GET" and request.url.path == "/api/v1/lab/readiness":
            return httpx.Response(200, json={"ready": True, "checks": []})
        if request.method == "GET" and request.url.path == "/api/v1/lab/runs":
            return httpx.Response(200, json={"items": [], "total": 0})
        if request.method == "POST" and request.url.path == "/api/v1/lab/runs":
            return httpx.Response(202, json={"run_id": run_id, "state": "PENDING"})
        if request.method == "GET" and request.url.path == f"/api/v1/lab/runs/{run_id}":
            # Always stuck in OBSERVING
            return httpx.Response(200, json={"run_id": run_id, "state": "OBSERVING", "progress": []})
        if request.method == "POST" and request.url.path == f"/api/v1/lab/runs/{run_id}/recover":
            return httpx.Response(202, json={"run_id": run_id, "state": "RECOVERING"})
        return httpx.Response(404, json={"detail": "not found"})

    client = httpx.Client(transport=httpx.MockTransport(handle_request))
    harness = DemoRehearsalHarness(
        base_url="http://localhost:8000",
        client=client,
        output_dir=tmp_path,
        poll_interval_seconds=0.01,
        timeout_seconds=0.05,  # Very short timeout to trigger cleanup
    )

    manifest = harness.build_manifest("aiopslab", "k8s_target_port_misconfig", execute=True)
    valid_sha = compute_manifest_sha256(manifest)

    report = harness.execute("aiopslab", "k8s_target_port_misconfig", approved_manifest_sha256=valid_sha)

    assert report["verdict"]["overall"] in {"incomplete", "failed"}
    # Cleanup was called!
    assert f"POST /api/v1/lab/runs/{run_id}/recover" in calls
    assert Path(report["report_path"]).exists()


def test_atomic_json_report_redacts_secrets_and_does_not_overwrite(tmp_path: Path) -> None:
    """Report writing must be atomic, redact sensitive keys, and never overwrite."""
    sensitive_data = {
        "suite_id": "iot-demo",
        "api_token": "secret_token_12345",
        "auth_secret": "my_super_secret",
        "nested": {
            "password": "p@ssword",
            "normal_key": "safe_value",
        },
        "items": [
            {"access_token": "token_abc", "target_id": "CAM-01"}
        ],
    }

    path1 = write_atomic_json_report(sensitive_data, output_dir=tmp_path, filename_prefix="rehearsal_test")
    path2 = write_atomic_json_report(sensitive_data, output_dir=tmp_path, filename_prefix="rehearsal_test")

    assert path1.exists()
    assert path2.exists()
    assert path1 != path2  # Must not overwrite

    # Verify redaction
    content = json.loads(path1.read_text(encoding="utf-8"))
    assert content["api_token"] == "***REDACTED***"
    assert content["auth_secret"] == "***REDACTED***"
    assert content["nested"]["password"] == "***REDACTED***"
    assert content["nested"]["normal_key"] == "safe_value"
    assert content["items"][0]["access_token"] == "***REDACTED***"
    assert content["items"][0]["target_id"] == "CAM-01"


def test_cli_preflight_returns_zero_and_does_no_mutation(tmp_path: Path, monkeypatch) -> None:
    """CLI preflight mode should print manifest and exit 0 without mutating."""
    def fake_get(url: str, *args, **kwargs):
        if "/api/v1/lab/readiness" in url:
            return httpx.Response(200, json={"ready": True, "checks": []})
        if "/api/v1/lab/runs" in url:
            return httpx.Response(200, json={"items": [], "total": 0})
        return httpx.Response(200, json={})

    monkeypatch.setattr("httpx.Client.get", fake_get)
    monkeypatch.setattr("httpx.Client.post", MagicMock(side_effect=AssertionError("POST not allowed in preflight")))

    code = main([
        "--suite", "aiopslab",
        "--scenario", "k8s_target_port_misconfig",
        "--output-dir", str(tmp_path),
    ])
    assert code == 0
