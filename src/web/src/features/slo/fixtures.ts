// Test-only observations. Runtime components must load the SLO API.
import type { ApplicationSlo, SloObjective } from './types';

const objective = (overrides: Partial<SloObjective>): SloObjective => ({
  kind: 'availability', objective: .99, threshold_ms: null, attained: .995,
  budget_remaining: .5, burn_rate_short: 3, burn_rate_long: .4,
  series: [.99, 1, .998, .997, null, .999, 1, .997, .998, .999, .999, 1, .998],
  state: 'at_risk', ...overrides,
});

export const sloFixture: ApplicationSlo = {
  application_id: 'hotel-reservation', display_name: 'Hotel Reservation',
  namespace: 'test-hotel-reservation', service_name: 'frontend',
  compliance_window: '24h', state: 'at_risk', reason: null,
  objectives: [objective({}), objective({
    kind: 'latency', objective: .95, threshold_ms: 300, attained: .99,
    budget_remaining: .8, burn_rate_short: .2, burn_rate_long: .1,
    series: [120, 180, 130, 140, 150, 160, 130, 125, 120, 150, 130, 140, 145], state: 'met',
  })],
};
