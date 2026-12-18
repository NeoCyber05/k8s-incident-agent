"""Immutable Agent Skills types."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Mapping


@dataclass(frozen=True)
class SkillError:
    path: Path
    code: str
    message: str


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    body: str
    directory: Path
    content_sha256: str
    license: str | None = None
    compatibility: str | None = None
    metadata: Mapping[str, str] | None = None


@dataclass(frozen=True)
class LoadedSkill:
    name: str
    body: str
    content_sha256: str
    registry_revision: str


@dataclass(frozen=True)
class PersonaPolicy:
    name: str
    allow_write: bool


@dataclass(frozen=True)
class SkillPolicyEntry:
    name: str
    personas: tuple[str, ...]
    effect: Literal["read-only", "may-propose"]
    requires_all: tuple[str, ...] = ()
    requires_any: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()


@dataclass(frozen=True)
class SkillPolicy:
    personas: Mapping[str, PersonaPolicy]
    skills: Mapping[str, SkillPolicyEntry]
    errors: tuple[SkillError, ...] = ()


@dataclass(frozen=True)
class GraphCapabilities:
    names: frozenset[str]
    allow_write: bool
