"""Validated discovery and lookup for configured lab suites."""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from k8s_incident_agent.lab.domain import LabScenario, LabSuite
from k8s_incident_agent.rca.log_profiles import load_log_profiles


class LabCatalogConfigurationError(ValueError):
    """A lab suite configuration is missing or internally inconsistent."""


class LabScenarioNotFoundError(KeyError):
    """A requested suite or scenario is not registered."""


class _UniqueKeySafeLoader(yaml.SafeLoader):
    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        seen: set[Any] = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in seen:
                raise yaml.constructor.ConstructorError(
                    "while constructing a mapping", node.start_mark,
                    f"duplicate YAML key {key!r}", key_node.start_mark,
                )
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


def _error(message: str, path: Path | None = None) -> LabCatalogConfigurationError:
    return LabCatalogConfigurationError(f"{path}: {message}" if path else message)


def _canonical_key(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value).casefold())


_PRIVATE_KEYS = {"expectedrootcause", "rootcause", "groundtruth", "expectedcause"}


def _normalise_text(value: str) -> str:
    return " ".join(value.split()).casefold()


def _contains_private_ground_truth(value: Any, expected: str) -> bool:
    if isinstance(value, Mapping):
        return any(
            _canonical_key(key) in _PRIVATE_KEYS
            or _contains_private_ground_truth(item, expected)
            for key, item in value.items()
        )
    if isinstance(value, list):
        return any(_contains_private_ground_truth(item, expected) for item in value)
    return isinstance(value, str) and _normalise_text(value) == _normalise_text(expected)


def _freeze_lists(value: Any) -> Any:
    """Recursively turn YAML-sourced lists into tuples.

    ``LabScenario`` (and ``ScenarioExplanation``) are strict pydantic models:
    a ``tuple[...]`` field never coerces a ``list`` input. Constructing those
    models directly in Python (as existing tests do) naturally produces
    tuples, but ``yaml.safe_load`` always produces plain lists -- so a suite
    YAML file that populates ``explanation.*`` or ``expected_alert_names``
    would otherwise fail validation on every load. This only reshapes
    containers (list -> tuple, mapping values recursively); it never touches
    scalar values, so it cannot mask or alter the private ground-truth check
    that runs against the raw YAML-shaped data beforehand.
    """

    if isinstance(value, Mapping):
        return {key: _freeze_lists(item) for key, item in value.items()}
    if isinstance(value, list):
        return tuple(_freeze_lists(item) for item in value)
    return value


def _load_yaml(path: Path) -> Any:
    try:
        with path.open("r", encoding="utf-8") as stream:
            return yaml.load(stream, Loader=_UniqueKeySafeLoader)
    except (OSError, yaml.YAMLError) as exc:
        raise _error(str(exc), path) from exc


def _load_suite(path: Path, registered_log_types: set[str]) -> LabSuite:
    document = _load_yaml(path)
    if not isinstance(document, Mapping):
        raise _error("suite document must be a mapping", path)
    raw_scenarios = document.get("scenarios")
    if not isinstance(raw_scenarios, list):
        raise _error("scenarios must be a list", path)

    suite_id = document.get("suite_id")
    scenarios: list[LabScenario] = []
    scenario_ids: set[str] = set()
    for index, raw_scenario in enumerate(raw_scenarios):
        if not isinstance(raw_scenario, Mapping):
            raise _error(f"scenarios.{index} must be a mapping", path)
        scenario_data = dict(raw_scenario)
        scenario_data["suite_id"] = suite_id
        expected = scenario_data.get("expected_root_cause")
        if isinstance(expected, str) and expected.strip():
            for field_name in ("public_metadata", "fixture_observations", "explanation"):
                if _contains_private_ground_truth(scenario_data.get(field_name), expected):
                    raise _error(
                        f"scenario {scenario_data.get('scenario_id')!r}.{field_name} contains private ground truth",
                        path,
                    )
        try:
            scenario = LabScenario.model_validate(_freeze_lists(scenario_data))
        except ValidationError as exc:
            raise _error(f"invalid scenario: {exc}", path) from exc
        if scenario.log_type is not None and scenario.log_type not in registered_log_types:
            raise _error(
                f"scenario {scenario.scenario_id!r} references unknown log_type {scenario.log_type!r}", path
            )
        if scenario.scenario_id in scenario_ids:
            raise _error(
                f"duplicate scenario_id {scenario.scenario_id!r} in suite {suite_id!r}", path
            )
        scenario_ids.add(scenario.scenario_id)
        scenarios.append(scenario)

    suite_data = dict(document)
    suite_data["scenarios"] = tuple(scenarios)
    try:
        return LabSuite.model_validate(suite_data)
    except ValidationError as exc:
        raise _error(f"invalid suite: {exc}", path) from exc


class LabCatalog:
    def __init__(self, suites: tuple[LabSuite, ...]) -> None:
        self._suites = suites
        self._suite_by_id = {suite.suite_id: suite for suite in suites}
        self._scenario_by_key = {
            (scenario.suite_id, scenario.scenario_id): scenario
            for suite in suites for scenario in suite.scenarios
        }

    @classmethod
    def from_directory(cls, path: str | Path, log_profiles_path: str | Path) -> "LabCatalog":
        suite_directory = Path(path)
        if not suite_directory.is_dir():
            raise _error("suite directory does not exist", suite_directory)
        registered_log_types = set(load_log_profiles(log_profiles_path).profiles)
        files = sorted(
            (*suite_directory.glob("*.yaml"), *suite_directory.glob("*.yml")),
            key=lambda item: item.name,
        )
        suites: list[LabSuite] = []
        suite_ids: set[str] = set()
        for suite_path in files:
            suite = _load_suite(suite_path, registered_log_types)
            if suite.suite_id in suite_ids:
                raise _error(f"duplicate suite_id {suite.suite_id!r}", suite_path)
            suite_ids.add(suite.suite_id)
            suites.append(suite)
        return cls(tuple(sorted(suites, key=lambda suite: suite.suite_id)))

    def list_suites(self) -> tuple[LabSuite, ...]:
        return self._suites

    def list_scenarios(self, suite_id: str | None = None) -> tuple[LabScenario, ...]:
        if suite_id is None:
            return tuple(scenario for suite in self._suites for scenario in suite.scenarios)
        suite = self._suite_by_id.get(suite_id)
        if suite is None:
            raise LabScenarioNotFoundError(f"lab suite {suite_id!r} was not found")
        return suite.scenarios

    def get_scenario(self, suite_id: str, scenario_id: str) -> LabScenario:
        # Saved predictive runs keep their original suite ID after the catalog merge.
        if suite_id == "predictive-demo":
            suite_id = "iot-demo"
        scenario = self._scenario_by_key.get((suite_id, scenario_id))
        if scenario is None:
            raise LabScenarioNotFoundError(
                f"lab scenario {scenario_id!r} was not found in suite {suite_id!r}"
            )
        return scenario
