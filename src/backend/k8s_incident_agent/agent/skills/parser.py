"""Parse and validate Agent Skills SKILL.md files."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import re

import yaml

from k8s_incident_agent.agent.skills.models import Skill, SkillError

_FRONTMATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.DOTALL)
_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_WHEN_RE = re.compile(r"(?i)(?:use when|dùng khi)")
_ALLOWED_KEYS = frozenset(
    {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
)
_MAX_NAME = 64
_MAX_DESCRIPTION = 1024
_MAX_BODY_LINES = 500
_MAX_BODY_CHARS = 24_000
_MAX_COMPATIBILITY = 500


def parse_skill_md(path: Path) -> tuple[Skill | None, tuple[SkillError, ...]]:
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        return None, (SkillError(path, "unreadable", str(exc)),)

    match = _FRONTMATTER.match(raw)
    if match is None:
        return None, (SkillError(path, "missing_frontmatter", "SKILL.md must start with YAML frontmatter"),)

    try:
        meta = yaml.safe_load(match.group(1)) or {}
    except yaml.YAMLError as exc:
        return None, (SkillError(path, "invalid_yaml", str(exc)),)
    if not isinstance(meta, dict):
        return None, (SkillError(path, "invalid_yaml", "frontmatter must be a mapping"),)

    errors: list[SkillError] = []
    unknown = sorted(str(key) for key in meta if str(key) not in _ALLOWED_KEYS)
    if unknown:
        errors.append(
            SkillError(path, "unknown_frontmatter", f"unsupported frontmatter keys: {', '.join(unknown)}")
        )

    name = str(meta.get("name") or "").strip()
    if not name or len(name) > _MAX_NAME or not _NAME_RE.fullmatch(name):
        errors.append(SkillError(path, "invalid_name", "name must be kebab-case [a-z0-9-]{1,64}"))
    elif path.parent.name != name:
        errors.append(
            SkillError(path, "directory_mismatch", f"directory {path.parent.name!r} must equal name {name!r}")
        )

    description = str(meta.get("description") or "").strip()
    if not description or len(description) > _MAX_DESCRIPTION:
        errors.append(SkillError(path, "invalid_description", "description is required and must be <= 1024 characters"))
    elif _WHEN_RE.search(description) is None:
        errors.append(
            SkillError(path, "description_missing_when", "description must include a use-when / dùng khi clause")
        )

    metadata = meta.get("metadata")
    parsed_metadata: dict[str, str] | None = None
    if metadata is not None:
        if not isinstance(metadata, dict) or any(not isinstance(value, (str, int, float, bool)) for value in metadata.values()):
            errors.append(SkillError(path, "invalid_metadata", "metadata must be a string-to-string map"))
        else:
            parsed_metadata = {str(key): str(value) for key, value in metadata.items()}

    license_value = meta.get("license")
    if license_value is not None and not isinstance(license_value, str):
        errors.append(SkillError(path, "invalid_license", "license must be a string"))
        license_value = None

    compatibility = meta.get("compatibility")
    if compatibility is not None:
        if not isinstance(compatibility, str) or not (1 <= len(compatibility) <= _MAX_COMPATIBILITY):
            errors.append(SkillError(path, "invalid_compatibility", "compatibility must be a string of 1-500 characters"))
            compatibility = None

    body = match.group(2).strip()
    if len(body) > _MAX_BODY_CHARS or len(body.splitlines()) > _MAX_BODY_LINES:
        errors.append(
            SkillError(
                path,
                "body_too_large",
                f"SKILL.md body must be <= {_MAX_BODY_LINES} lines and {_MAX_BODY_CHARS} characters",
            )
        )

    if errors:
        return None, tuple(errors)

    return (
        Skill(
            name=name,
            description=description,
            body=body,
            directory=path.parent,
            content_sha256=sha256(body.encode("utf-8")).hexdigest(),
            license=license_value,
            compatibility=compatibility,
            metadata=parsed_metadata,
        ),
        (),
    )
