export type SloState = 'met' | 'at_risk' | 'breached' | 'no_data';

export interface SloObjective {
  kind: 'availability' | 'latency';
  objective: number;
  threshold_ms?: number | null;
  attained: number | null;
  budget_remaining: number | null;
  burn_rate_short: number | null;
  burn_rate_long: number | null;
  series: (number | null)[];
  state: SloState;
}

export interface ApplicationSlo {
  application_id: string;
  display_name: string;
  namespace: string;
  service_name?: string | null;
  compliance_window: string;
  state: SloState;
  reason?: string | null;
  objectives: SloObjective[];
}

export interface SloOverview {
  evaluated_at: string;
  items: ApplicationSlo[];
}
