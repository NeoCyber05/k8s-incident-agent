/**
 * Pure, render-free helpers for the lab presenter UI (Task 8).
 *
 * Keeping this logic out of LabPage.tsx lets us unit-test scenario
 * visibility, source labelling, and idempotency-key lifecycle without
 * rendering React at all.
 */
import type { LabDomain, LabScenario } from '../../api/types';
import type { StatusBadgeTone } from '../../components/StatusBadge';

/**
 * Scenarios visible under a given domain tab.
 *
 * - A scenario with no `domain` set is treated as `cloud` (legacy AIOpsLab
 *   scenarios predate the domain field).
 * - Fixture scenarios are hidden unless `includeFixtures` is true, so the
 *   presenter can default to a clean "real signal only" view and opt back
 *   into fixtures explicitly.
 */
export function visibleScenarios(
  scenarios: LabScenario[],
  domain: LabDomain,
  includeFixtures: boolean,
): LabScenario[] {
  return scenarios.filter((scenario) => {
    const scenarioDomain: LabDomain = scenario.domain ?? 'cloud';
    if (scenarioDomain !== domain) return false;
    if (scenario.execution_mode === 'fixture' && !includeFixtures) return false;
    return true;
  });
}

export type SourceLabel = 'Cloud lab thật' | 'Thiết bị IoT mô phỏng' | 'Dữ liệu dựng sẵn';

export interface SourceLabelInput {
  execution_mode: string;
  domain?: LabDomain;
}

/** Exact Vietnamese source labels required by the demo narrative (never translate ad hoc elsewhere). */
export function sourceLabel(scenario: SourceLabelInput): SourceLabel {
  if (scenario.execution_mode === 'fixture') return 'Dữ liệu dựng sẵn';
  return scenario.domain === 'iot' ? 'Thiết bị IoT mô phỏng' : 'Cloud lab thật';
}

export function sourceLabelTone(label: SourceLabel): StatusBadgeTone {
  if (label === 'Dữ liệu dựng sẵn') return 'info';
  if (label === 'Thiết bị IoT mô phỏng') return 'warning';
  return 'warning';
}

export function scenarioKeyOf(scenario: Pick<LabScenario, 'suite_id' | 'scenario_id'>): string {
  return `${scenario.suite_id}:${scenario.scenario_id}`;
}

export interface IdempotencyState {
  key: string;
  scenarioKey: string;
}

/** crypto.randomUUID when available (browsers/node18+); a readable fallback otherwise. */
export function createIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `demo-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

export interface ResolveIdempotencyKeyOptions {
  /** True when this submit is a retry of a POST whose outcome is unknown (network error, timeout, 5xx). */
  retry: boolean;
  /** True once the previous run for this scenario reached a terminal/cleaned-up state. */
  previousRunCleanedUp: boolean;
}

/**
 * Decide which idempotency key to send with the next `startLabRun` call.
 *
 * Rules (see Task 8 plan):
 * - Retrying an ambiguous POST for the *same* scenario reuses the same key,
 *   so the backend can dedupe instead of creating a second run.
 * - A deliberate new run for the same scenario only gets a new key once the
 *   previous run has been cleaned up (recovered/completed/cancelled).
 * - Switching to a different scenario always mints a fresh key.
 */
export function resolveIdempotencyKey(
  current: IdempotencyState | null,
  scenarioKey: string,
  options: ResolveIdempotencyKeyOptions,
  generateKey: () => string = createIdempotencyKey,
): IdempotencyState {
  if (current && current.scenarioKey === scenarioKey) {
    if (options.retry) return current;
    if (!options.previousRunCleanedUp) return current;
  }
  return { key: generateKey(), scenarioKey };
}
