from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from k8s_incident_agent.providers.contracts import (
    InvocationContext,
    ProviderCapability,
    ProviderError,
    ProviderErrorCode,
)
from k8s_incident_agent.providers.runner import (
    BundleVerificationError,
    ProviderBundleVerifier,
    ProviderInstallManager,
    ProviderRunnerProtocol,
    SubprocessProviderInvoker,
)
from k8s_incident_agent.providers.schemas import ProviderManifest


@pytest.fixture
def tmp_path() -> Path:
    # The managed Windows pytest temp root currently denies pytest's cleanup
    # pass; use a per-test directory without the tmpdir finalizer here.
    return Path(tempfile.mkdtemp(prefix="aiops-runner-"))


def _manifest(digest: str, signature: str = "") -> ProviderManifest:
    return ProviderManifest(
        provider_id="prometheus",
        display_name="Prometheus",
        version="1.0.0",
        protocol_version="v1",
        artifact_digest=digest,
        artifact_signature=signature,
        dependency_lock={"httpx": "0.27.0"},
        capabilities=frozenset({ProviderCapability.METRICS_QUERY_RANGE}),
        configuration_schema={"type": "object"},
    )


def _bundle(path: Path, private_key: Ed25519PrivateKey, *, symlink: bool = False) -> ProviderManifest:
    entries = {
        "manifest.json": b"{}",
        "provider.py": (
            b"import json, sys\n"
            b"request=json.load(sys.stdin)\n"
            b"print(json.dumps({'value': request['input'], 'metadata': {'ok': True}}))\n"
        ),
        "wheelhouse/httpx-0.27.0-py3-none-any.whl": b"wheel",
        "dependency.lock": b"httpx==0.27.0\n",
    }
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
        if symlink:
            info = zipfile.ZipInfo("evil-link")
            info.create_system = 3
            info.external_attr = (0o120777 << 16) | 0o777
            archive.writestr(info, b"../../outside")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    signature = base64.b64encode(private_key.sign(path.read_bytes())).decode()
    return _manifest(digest, signature)


def test_bundle_verifier_checks_digest_signature_protocol_and_wheelhouse(tmp_path: Path):
    key = Ed25519PrivateKey.generate()
    archive = tmp_path / "provider.zip"
    manifest = _bundle(archive, key)
    verifier = ProviderBundleVerifier(
        trusted_public_keys=(key.public_key(),), expected_protocol_version="v1"
    )

    result = verifier.verify(archive, manifest)

    assert result.archive_digest == manifest.artifact_digest
    assert result.manifest.provider_id == "prometheus"


def test_bundle_verifier_rejects_zip_slip_and_symlink(tmp_path: Path):
    key = Ed25519PrivateKey.generate()
    archive = tmp_path / "provider.zip"
    manifest = _bundle(archive, key, symlink=True)
    verifier = ProviderBundleVerifier((key.public_key(),), "v1")

    with pytest.raises(BundleVerificationError, match="symlink"):
        verifier.verify(archive, manifest)


def test_install_manager_keeps_active_version_when_upgrade_health_fails(tmp_path: Path):
    key = Ed25519PrivateKey.generate()
    first = tmp_path / "first.zip"
    first_manifest = _bundle(first, key)
    manager = ProviderInstallManager(tmp_path / "plugins", ProviderBundleVerifier((key.public_key(),), "v1"))
    manager.install(first, first_manifest, healthcheck=lambda _: True)
    assert manager.active_version("prometheus") == "1.0.0"

    second = tmp_path / "second.zip"
    second_manifest = _bundle(second, key)
    second_manifest = second_manifest.model_copy(update={"version": "2.0.0"})
    with pytest.raises(ProviderError) as error:
        manager.install(second, second_manifest, healthcheck=lambda _: False)

    assert error.value.code == ProviderErrorCode.DEPENDENCY_FAILED
    assert manager.active_version("prometheus") == "1.0.0"


def test_subprocess_invoker_maps_timeout_and_crash_without_stopping(tmp_path: Path):
    provider_dir = tmp_path / "provider" / "1.0.0"
    provider_dir.mkdir(parents=True)
    (provider_dir / "provider.py").write_text(
        "import sys,time\n"
        "if sys.argv[1] == 'sleep': time.sleep(2)\n"
        "elif sys.argv[1] == 'crash': raise RuntimeError('boom')\n"
        "else: print('{\"value\": {\"ok\": true}, \"metadata\": {}}')\n",
        encoding="utf-8",
    )
    invoker = SubprocessProviderInvoker({"prometheus": provider_dir})
    context = InvocationContext(
        invocation_id="i1", correlation_id="c1", deadline_at=__import__("datetime").datetime.now(__import__("datetime").timezone.utc) + __import__("datetime").timedelta(seconds=30)
    )

    with pytest.raises(ProviderError) as timeout:
        invoker.invoke("prometheus", "sleep", {}, context, timeout_seconds=0.05)
    assert timeout.value.code == ProviderErrorCode.TIMEOUT

    with pytest.raises(ProviderError) as crashed:
        invoker.invoke("prometheus", "crash", {}, context, timeout_seconds=1)
    assert crashed.value.code == ProviderErrorCode.INTERNAL


def test_runner_protocol_requires_internal_service_token():
    protocol = ProviderRunnerProtocol(service_token="runner-secret")

    with pytest.raises(ProviderError) as error:
        protocol.health("wrong-token", "prometheus")
    assert error.value.code == ProviderErrorCode.AUTH_FAILED
