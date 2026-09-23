import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { fetchTargets } from '../targets/api';
import { fetchLabSuites, fetchLabScenarios } from '../lab/api';
import type { SessionScope } from './sessionTypes';
import type { LabScenario, LabSuite, OperationalTargetSummary } from '../../api/types';

export interface ScopePickerProps {
  value: SessionScope;
  onChange: (scope: SessionScope) => void;
  disabled?: boolean;
}

export const ScopePicker: React.FC<ScopePickerProps> = ({
  value,
  onChange,
  disabled = false,
}) => {
  const { data: targets = [] } = useQuery<OperationalTargetSummary[]>({
    queryKey: ['targets'],
    queryFn: fetchTargets,
  });

  const { data: suitesData } = useQuery({
    queryKey: ['lab-suites'],
    queryFn: fetchLabSuites,
  });

  const currentSuiteId = value.type === 'LAB_SCENARIO' ? value.suite_id : undefined;

  const { data: scenariosData } = useQuery({
    queryKey: ['lab-scenarios', currentSuiteId],
    queryFn: () => fetchLabScenarios(currentSuiteId),
    enabled: value.type === 'LAB_SCENARIO',
  });

  const suites: LabSuite[] = suitesData?.items ?? [];
  const scenarios: LabScenario[] = scenariosData?.items ?? [];

  const handleTypeChange = (newType: 'SYSTEM' | 'TARGET' | 'LAB_SCENARIO') => {
    if (newType === 'SYSTEM') {
      onChange({ type: 'SYSTEM' });
    } else if (newType === 'TARGET') {
      const defaultTarget = targets[0]?.target_id ?? 'hotel-reservation';
      onChange({ type: 'TARGET', target_id: defaultTarget });
    } else if (newType === 'LAB_SCENARIO') {
      const defaultSuite = suites[0]?.suite_id ?? 'default';
      const defaultScenario = scenarios[0]?.scenario_id ?? 'hotel-fail';
      onChange({
        type: 'LAB_SCENARIO',
        suite_id: defaultSuite,
        scenario_id: defaultScenario,
      });
    }
  };

  return (
    <div className="assistant-scope-picker" role="region" aria-label="Phạm vi điều tra">
      <div className="assistant-scope-type-row">
        <label htmlFor="scope-type-select" className="assistant-scope-label">
          Phạm vi
        </label>
        <select
          id="scope-type-select"
          className="assistant-scope-select"
          aria-label="Loại phạm vi"
          value={value.type}
          disabled={disabled}
          onChange={(e) => handleTypeChange(e.target.value as any)}
        >
          <option value="SYSTEM">Toàn hệ thống</option>
          <option value="TARGET">Mục tiêu vận hành</option>
          <option value="LAB_SCENARIO">Kịch bản thực nghiệm</option>
        </select>
      </div>

      {value.type === 'TARGET' ? (
        <div className="assistant-scope-detail-row">
          <label htmlFor="scope-target-select" className="assistant-scope-label">
            Target
          </label>
          <select
            id="scope-target-select"
            className="assistant-scope-select"
            aria-label="Target"
            value={value.target_id}
            disabled={disabled}
            onChange={(e) => onChange({ type: 'TARGET', target_id: e.target.value })}
          >
            {targets.length === 0 ? (
              <option value={value.target_id}>{value.target_id}</option>
            ) : (
              targets.map((t) => (
                <option key={t.target_id} value={t.target_id}>
                  {t.target_id} ({t.observed_state})
                </option>
              ))
            )}
          </select>
        </div>
      ) : null}

      {value.type === 'LAB_SCENARIO' ? (
        <div className="assistant-scope-detail-row">
          <label htmlFor="scope-suite-select" className="assistant-scope-label">
            Suite
          </label>
          <select
            id="scope-suite-select"
            className="assistant-scope-select"
            aria-label="Suite"
            value={value.suite_id}
            disabled={disabled}
            onChange={(e) =>
              onChange({
                ...value,
                suite_id: e.target.value,
              })
            }
          >
            {suites.length === 0 ? (
              <option value={value.suite_id}>{value.suite_id}</option>
            ) : (
              suites.map((s: LabSuite) => (
                <option key={s.suite_id} value={s.suite_id}>
                  {s.name || s.suite_id}
                </option>
              ))
            )}
          </select>

          <label htmlFor="scope-scenario-select" className="assistant-scope-label">
            Scenario
          </label>
          <select
            id="scope-scenario-select"
            className="assistant-scope-select"
            aria-label="Scenario"
            value={value.scenario_id}
            disabled={disabled}
            onChange={(e) =>
              onChange({
                ...value,
                scenario_id: e.target.value,
              })
            }
          >
            {scenarios.length === 0 ? (
              <option value={value.scenario_id}>{value.scenario_id}</option>
            ) : (
              scenarios.map((sc: LabScenario) => (
                <option key={sc.scenario_id} value={sc.scenario_id}>
                  {sc.public_metadata?.name || sc.scenario_id}
                </option>
              ))
            )}
          </select>
        </div>
      ) : null}
    </div>
  );
};
