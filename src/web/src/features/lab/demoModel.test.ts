import { describe, expect, it } from 'vitest';
import {
  createIdempotencyKey,
  resolveIdempotencyKey,
  scenarioKeyOf,
  sourceLabel,
  visibleScenarios,
} from './demoModel';
import type { LabScenario } from '../../api/types';

function scenario(overrides: Partial<LabScenario> = {}): LabScenario {
  return {
    suite_id: 'aiopslab',
    scenario_id: 'misconfig_app_hotel_res',
    public_metadata: {
      name: 'Hotel Reservation Misconfiguration',
      application: 'hotel-reservation',
      problem_id: 'hotel-res-1',
      service: 'frontend',
      environment: 'staging',
      severity: 'critical',
      description: 'desc',
      fault_type: 'misconfiguration',
      phase: 'mitigation',
    },
    execution_mode: 'fixture',
    signal_family: 'availability',
    log_type: 'hotel_reservation',
    ...overrides,
  };
}

describe('visibleScenarios', () => {
  it('treats a scenario with no domain field as cloud', () => {
    const scenarios = [scenario({ execution_mode: 'telemetry' })];
    expect(visibleScenarios(scenarios, 'cloud', true)).toEqual(scenarios);
    expect(visibleScenarios(scenarios, 'iot', true)).toEqual([]);
  });

  it('filters by explicit domain', () => {
    const cloudScenario = scenario({ scenario_id: 'cloud-1', domain: 'cloud', execution_mode: 'telemetry' });
    const iotScenario = scenario({ scenario_id: 'iot-1', domain: 'iot', execution_mode: 'telemetry' });
    const scenarios = [cloudScenario, iotScenario];

    expect(visibleScenarios(scenarios, 'cloud', true)).toEqual([cloudScenario]);
    expect(visibleScenarios(scenarios, 'iot', true)).toEqual([iotScenario]);
  });

  it('hides fixtures unless includeFixtures is true', () => {
    const fixture = scenario({ execution_mode: 'fixture' });
    const telemetry = scenario({ scenario_id: 'telemetry-1', execution_mode: 'telemetry' });
    const scenarios = [fixture, telemetry];

    expect(visibleScenarios(scenarios, 'cloud', false)).toEqual([telemetry]);
    expect(visibleScenarios(scenarios, 'cloud', true)).toEqual(scenarios);
  });
});

describe('sourceLabel', () => {
  it('labels fixtures as dựng sẵn regardless of domain', () => {
    expect(sourceLabel({ execution_mode: 'fixture', domain: 'iot' })).toBe('Dữ liệu dựng sẵn');
    expect(sourceLabel({ execution_mode: 'fixture', domain: 'cloud' })).toBe('Dữ liệu dựng sẵn');
  });

  it('labels iot telemetry as thiết bị mô phỏng', () => {
    expect(sourceLabel({ execution_mode: 'telemetry', domain: 'iot' })).toBe('Thiết bị IoT mô phỏng');
  });

  it('labels cloud telemetry (or undefined domain) as cloud lab thật', () => {
    expect(sourceLabel({ execution_mode: 'telemetry', domain: 'cloud' })).toBe('Cloud lab thật');
    expect(sourceLabel({ execution_mode: 'telemetry', domain: undefined })).toBe('Cloud lab thật');
  });
});

describe('scenarioKeyOf', () => {
  it('combines suite and scenario id', () => {
    expect(scenarioKeyOf({ suite_id: 'aiopslab', scenario_id: 'x' })).toBe('aiopslab:x');
  });
});

describe('createIdempotencyKey', () => {
  it('returns a non-empty, unique-looking string each call', () => {
    const a = createIdempotencyKey();
    const b = createIdempotencyKey();
    expect(a).toBeTruthy();
    expect(b).toBeTruthy();
    expect(a).not.toBe(b);
  });
});

describe('resolveIdempotencyKey', () => {
  it('mints a new key when there is no previous state', () => {
    const resolved = resolveIdempotencyKey(null, 'aiopslab:x', { retry: false, previousRunCleanedUp: true }, () => 'key-1');
    expect(resolved).toEqual({ key: 'key-1', scenarioKey: 'aiopslab:x' });
  });

  it('mints a new key when the scenario changed, even mid-retry', () => {
    const current = { key: 'key-1', scenarioKey: 'aiopslab:x' };
    const resolved = resolveIdempotencyKey(
      current,
      'aiopslab:y',
      { retry: true, previousRunCleanedUp: false },
      () => 'key-2',
    );
    expect(resolved).toEqual({ key: 'key-2', scenarioKey: 'aiopslab:y' });
  });

  it('keeps the same key when retrying an ambiguous POST for the same scenario', () => {
    const current = { key: 'key-1', scenarioKey: 'aiopslab:x' };
    const resolved = resolveIdempotencyKey(
      current,
      'aiopslab:x',
      { retry: true, previousRunCleanedUp: false },
      () => 'key-should-not-be-used',
    );
    expect(resolved).toEqual(current);
  });

  it('keeps the same key for the same scenario until the previous run is cleaned up', () => {
    const current = { key: 'key-1', scenarioKey: 'aiopslab:x' };
    const resolved = resolveIdempotencyKey(
      current,
      'aiopslab:x',
      { retry: false, previousRunCleanedUp: false },
      () => 'key-should-not-be-used',
    );
    expect(resolved).toEqual(current);
  });

  it('mints a new key for a deliberate new run after the previous run was cleaned up', () => {
    const current = { key: 'key-1', scenarioKey: 'aiopslab:x' };
    const resolved = resolveIdempotencyKey(
      current,
      'aiopslab:x',
      { retry: false, previousRunCleanedUp: true },
      () => 'key-2',
    );
    expect(resolved).toEqual({ key: 'key-2', scenarioKey: 'aiopslab:x' });
  });
});
