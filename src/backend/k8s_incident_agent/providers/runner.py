"""Isolated provider bundle verification, activation, and invocation.

The runner deliberately treats a provider as an untrusted subprocess.  The
signed allow-list is the v1 trust boundary; this module does not claim to
provide a network sandbox.
"""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import inspect
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
import zipfile
from typing import Any, Callable, Iterable, Mapping, Sequence

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from k8s_incident_agent.providers.contracts import (
    InvocationContext,
    ProviderError,
    ProviderErrorCode,
    ProviderResult,
    redact_provider_metadata,
)
from k8s_incident_agent.providers.schemas import ProviderManifest


class BundleVerificationError(ValueError):
    """The archive is not an allowed, self-contained provider bundle."""


@dataclass(frozen=True)
class VerifiedBundle:
    archive_path: Path
    archive_digest: str
    manifest: ProviderManifest


def _digest_hex(value: str) -> str:
    return value.removeprefix("sha256:").lower()


def _safe_member(name: str) -> PurePosixPath:
    path = PurePosixPath(name)
    if not name or path.is_absolute() or ".." in path.parts:
        raise BundleVerificationError(f"unsafe archive path: {name!r}")
    if "\\" in name:
        raise BundleVerificationError(f"unsafe archive path: {name!r}")
    return path


class ProviderBundleVerifier:
    """Verify archive integrity, signature, protocol, and locked wheelhouse."""

    def __init__(
        self,
        trusted_public_keys: Iterable[Ed25519PublicKey],
        expected_protocol_version: str,
    ) -> None:
        self._keys = tuple(trusted_public_keys)
        self.expected_protocol_version = expected_protocol_version

    def verify(self, archive_path: Path, manifest: ProviderManifest) -> VerifiedBundle:
        archive_path = Path(archive_path)
        if not archive_path.is_file():
            raise BundleVerificationError("provider archive does not exist")
        archive_bytes = archive_path.read_bytes()
        digest = hashlib.sha256(archive_bytes).hexdigest()
        if _digest_hex(manifest.artifact_digest) != digest:
            raise BundleVerificationError("provider archive digest mismatch")
        if manifest.protocol_version != self.expected_protocol_version:
            raise BundleVerificationError("provider protocol mismatch")
        try:
            signature = base64.b64decode(manifest.artifact_signature, validate=True)
        except Exception as exc:  # pragma: no cover - defensive parsing path
            raise BundleVerificationError("provider signature is not valid base64") from exc
        if not self._keys:
            raise BundleVerificationError("provider trust store is empty")
        if not any(self._valid_signature(key, signature, archive_bytes) for key in self._keys):
            raise BundleVerificationError("provider archive signature verification failed")

        try:
            with zipfile.ZipFile(archive_path) as archive:
                names: set[str] = set()
                wheelhouse = False
                for info in archive.infolist():
                    _safe_member(info.filename)
                    if info.filename in names:
                        raise BundleVerificationError("duplicate archive member")
                    names.add(info.filename)
                    mode = (info.external_attr >> 16) & 0o170000
                    if mode == 0o120000:
                        raise BundleVerificationError("symlink archive member is not allowed")
                    wheelhouse = wheelhouse or info.filename.startswith("wheelhouse/")
                if "provider.py" not in names or "dependency.lock" not in names or not wheelhouse:
                    raise BundleVerificationError("bundle must contain provider.py, dependency.lock, and wheelhouse")
                lock = archive.read("dependency.lock").decode("utf-8")
        except (zipfile.BadZipFile, UnicodeDecodeError) as exc:
            raise BundleVerificationError("provider archive is invalid") from exc

        locked: dict[str, str] = {}
        for line in lock.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "==" not in line:
                raise BundleVerificationError("dependency.lock must use pinned name==version entries")
            name, version = (part.strip() for part in line.split("==", 1))
            if not name or not version or name in locked:
                raise BundleVerificationError("dependency.lock contains an invalid or duplicate entry")
            locked[name] = version
        expected = dict(manifest.dependency_lock)
        if locked != expected:
            raise BundleVerificationError("dependency lock does not match catalogue manifest")
        return VerifiedBundle(archive_path, digest, manifest)

    @staticmethod
    def _valid_signature(key: Ed25519PublicKey, signature: bytes, payload: bytes) -> bool:
        try:
            key.verify(signature, payload)
        except InvalidSignature:
            return False
        return True


def _provider_error_for_verification(provider_id: str, error: BundleVerificationError) -> ProviderError:
    message = str(error)
    code = (
        ProviderErrorCode.PROTOCOL_MISMATCH
        if "protocol" in message
        else ProviderErrorCode.DEPENDENCY_FAILED
    )
    return ProviderError(provider_id=provider_id, code=code, message=message)


_SAFE_COMPONENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


class ProviderInstallManager:
    """Stage provider bundles and atomically switch a text active-version pointer."""

    def __init__(self, root: Path, verifier: ProviderBundleVerifier) -> None:
        self.root = Path(root)
        self.verifier = verifier
        self.root.mkdir(parents=True, exist_ok=True)

    def install(
        self,
        archive_path: Path,
        manifest: ProviderManifest,
        *,
        healthcheck: Callable[[Path], bool] | None = None,
    ) -> Path:
        try:
            verified = self.verifier.verify(archive_path, manifest)
        except BundleVerificationError as exc:
            raise _provider_error_for_verification(manifest.provider_id, exc) from exc
        provider_root = self._provider_root(manifest.provider_id)
        provider_root.mkdir(parents=True, exist_ok=True)
        final = provider_root / manifest.version
        staging = provider_root / f".staging-{manifest.version}-{uuid.uuid4().hex}"
        try:
            self._extract_verified(verified, staging)
            if healthcheck is not None and not healthcheck(staging):
                raise ProviderError(
                    provider_id=manifest.provider_id,
                    code=ProviderErrorCode.DEPENDENCY_FAILED,
                    message="provider health check failed before activation",
                )
            if final.exists():
                # Reinstall is idempotent only when the existing content is already active.
                if self.active_version(manifest.provider_id) == manifest.version:
                    return final
                shutil.rmtree(final)
            os.replace(staging, final)
            self._activate(manifest.provider_id, manifest.version)
            return final
        except ProviderError:
            self._discard(staging)
            raise
        except Exception as exc:
            self._discard(staging)
            raise ProviderError(
                provider_id=manifest.provider_id,
                code=ProviderErrorCode.INTERNAL,
                message="provider installation failed",
                metadata={"error": str(exc)},
            ) from exc

    def rollback(
        self,
        provider_id: str,
        version: str,
        *,
        healthcheck: Callable[[Path], bool] | None = None,
    ) -> Path:
        self._validate_component(provider_id)
        self._validate_component(version)
        target = self._provider_root(provider_id) / version
        if not target.is_dir():
            raise ProviderError(provider_id=provider_id, code=ProviderErrorCode.NOT_INSTALLED, message="provider version is not installed")
        if healthcheck is not None and not healthcheck(target):
            raise ProviderError(provider_id=provider_id, code=ProviderErrorCode.DEPENDENCY_FAILED, message="provider health check failed during rollback")
        self._activate(provider_id, version)
        return target

    def active_version(self, provider_id: str) -> str | None:
        pointer = self._provider_root(provider_id) / "active"
        try:
            value = pointer.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            return None
        return value or None

    def active_path(self, provider_id: str) -> Path | None:
        version = self.active_version(provider_id)
        if version is None:
            return None
        path = self._provider_root(provider_id) / version
        return path if path.is_dir() else None

    def _provider_root(self, provider_id: str) -> Path:
        self._validate_component(provider_id)
        return self.root / provider_id

    @staticmethod
    def _validate_component(value: str) -> None:
        if not _SAFE_COMPONENT.fullmatch(value):
            raise ValueError("provider path component is invalid")

    def _activate(self, provider_id: str, version: str) -> None:
        pointer = self._provider_root(provider_id) / "active"
        temporary = pointer.with_name(f".active-{uuid.uuid4().hex}")
        temporary.write_text(version + "\n", encoding="utf-8")
        os.replace(temporary, pointer)

    @staticmethod
    def _discard(path: Path) -> None:
        if path.exists():
            shutil.rmtree(path, ignore_errors=True)

    @staticmethod
    def _extract_verified(bundle: VerifiedBundle, destination: Path) -> None:
        destination.mkdir(parents=True, exist_ok=False)
        with zipfile.ZipFile(bundle.archive_path) as archive:
            for info in archive.infolist():
                member = _safe_member(info.filename)
                target = destination.joinpath(*member.parts)
                target_parent = target.parent.resolve()
                if destination.resolve() not in target_parent.parents and target_parent != destination.resolve():
                    raise BundleVerificationError("archive extraction escaped destination")
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as source, target.open("wb") as output:
                    shutil.copyfileobj(source, output)


class SubprocessProviderInvoker:
    """Invoke the active bundle in a child process with a hard deadline."""

    def __init__(self, active_roots: Mapping[str, Path]) -> None:
        self.active_roots = dict(active_roots)

    def invoke(
        self,
        provider_id: str,
        operation: str,
        input: Mapping[str, Any],
        context: InvocationContext,
        *,
        timeout_seconds: float,
        capability: str = "",
    ) -> ProviderResult[dict[str, Any]]:
        root = self.active_roots.get(provider_id)
        entrypoint = root / "provider.py" if root is not None else None
        if entrypoint is None or not entrypoint.is_file():
            raise ProviderError(provider_id=provider_id, code=ProviderErrorCode.NOT_INSTALLED, message="provider is not active")
        timeout = max(0.01, min(float(timeout_seconds), max(0.01, context.remaining_seconds())))
        request = {"capability": capability, "operation": operation, "input": dict(input), "context": context.model_dump(mode="json")}
        started = datetime.now(timezone.utc)
        try:
            completed = subprocess.run(
                [sys.executable, str(entrypoint), operation],
                input=json.dumps(request),
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=str(root),
                env={"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(root)},
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ProviderError(provider_id=provider_id, code=ProviderErrorCode.TIMEOUT, message="provider invocation timed out", retryable=True) from exc
        except OSError as exc:
            raise ProviderError(provider_id=provider_id, code=ProviderErrorCode.INTERNAL, message="provider subprocess could not start", metadata={"error": str(exc)}) from exc
        if completed.returncode != 0:
            raise ProviderError(provider_id=provider_id, code=ProviderErrorCode.INTERNAL, message="provider subprocess failed", metadata={"returncode": completed.returncode, "stderr": completed.stderr[-512:]})
        try:
            response = json.loads(completed.stdout)
            value = response.get("value", response)
            metadata = response.get("metadata", {})
            if not isinstance(metadata, dict):
                raise ValueError("metadata must be an object")
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            raise ProviderError(provider_id=provider_id, code=ProviderErrorCode.PROTOCOL_MISMATCH, message="provider returned invalid response") from exc
        latency_ms = max(0, int((datetime.now(timezone.utc) - started).total_seconds() * 1000))
        return ProviderResult(provider_id=provider_id, value=value, latency_ms=latency_ms, metadata=redact_provider_metadata(metadata))


class ProviderRunnerProtocol:
    """Versioned internal service boundary guarded by a runner-only token."""

    protocol_version = "v1"

    def __init__(self, service_token: str, runner: Any | None = None) -> None:
        if not service_token:
            raise ValueError("provider runner service token must not be empty")
        self._service_token = service_token
        self._runner = runner

    def _authorize(self, token: str) -> None:
        import hmac

        if not hmac.compare_digest(token, self._service_token):
            raise ProviderError(provider_id="provider-runner", code=ProviderErrorCode.AUTH_FAILED, message="invalid provider runner service token")

    def health(self, token: str, provider_id: str) -> dict[str, Any]:
        self._authorize(token)
        if self._runner is None:
            return {"protocol_version": self.protocol_version, "provider_id": provider_id, "healthy": True}
        return self._runner.health(provider_id)

    def install(self, token: str, *args: Any, **kwargs: Any) -> Any:
        self._authorize(token)
        if self._runner is None:
            raise ProviderError(provider_id="provider-runner", code=ProviderErrorCode.INTERNAL, message="runner is not configured")
        return self._runner.install(*args, **kwargs)

    def invoke(self, token: str, *args: Any, **kwargs: Any) -> Any:
        self._authorize(token)
        if self._runner is None:
            raise ProviderError(provider_id="provider-runner", code=ProviderErrorCode.INTERNAL, message="runner is not configured")
        return self._runner.invoke(*args, **kwargs)

