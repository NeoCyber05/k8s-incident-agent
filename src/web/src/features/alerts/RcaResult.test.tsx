import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { RcaRun } from '../../api/types';
import { RcaResult } from './RcaResult';

const buildRcaRun = (): RcaRun => ({
  id: 'run-1',
  analysis_version: 1,
  state: 'COMPLETED',
  model: 'test/model',
  started_at: '2026-09-04T04:00:00Z',
  completed_at: '2026-09-04T04:01:00Z',
  report: {
    id: 'report-1',
    summary: 'Database connectivity failed.',
    root_causes: [],
    suggested_actions: [],
    missing_data: [],
    overall_confidence: 0.91,
    agent_thoughts: [],
    tool_calls: [],
    created_at: '2026-09-04T04:01:00Z',
  },
  evidences: [
    {
      id: 'ev-log-1',
      type: 'LOG',
      query_template_id: 'error_logs',
      checksum: 'log-checksum',
      redacted_excerpt: 'ERROR database connection timeout',
      freshness: '2026-09-04T04:00:30Z',
      parameters: {
        profile_log_type: 'application_json',
        query: '{service="hotel-geo-service"} |~ "error"',
      },
      time_range: {
        start: '2026-09-04T03:55:00Z',
        end: '2026-09-04T04:00:00Z',
      },
      parsed: [
        {
          timestamp: '2026-09-04T03:59:51Z',
          severity: 'ERROR',
          service: 'hotel-geo-service',
          environment: 'production',
          event_type: 'database_error',
          message: 'Database connection timeout',
          attributes: { error_type: 'DBConnectionPoolTimeout' },
        },
        {
          timestamp: '2026-09-04T03:59:40Z',
          severity: 'INFO',
          service: 'hotel-geo-service',
          environment: 'production',
          event_type: 'request',
          message: 'Request accepted',
          attributes: { route: '/hotels/search' },
        },
      ],
      metadata: { parser: 'json' },
    },
    {
      id: 'ev-metric-1',
      type: 'METRIC',
      query_template_id: 'error_ratio',
      checksum: 'metric-checksum',
      redacted_excerpt: 'Metric-only content must not appear in the log table',
      freshness: '2026-09-04T04:00:30Z',
    },
  ],
} as RcaRun);

describe('RcaResult incident logs', () => {
  it('renders parsed LOG evidence as an incident-scoped log snapshot', () => {
    render(<RcaResult rcaRun={buildRcaRun()} />);

    expect(screen.getByRole('heading', { name: 'Incident logs' })).toBeInTheDocument();
    expect(screen.getByText('Snapshot used by this RCA run')).toBeInTheDocument();
    expect(screen.getByText('error_logs')).toBeInTheDocument();
    expect(screen.getByText('application_json')).toBeInTheDocument();
    expect(screen.getByText('Database connection timeout')).toBeInTheDocument();
    expect(screen.getByText('Request accepted')).toBeInTheDocument();
    expect(screen.queryByText(/Metric-only content/)).not.toBeInTheDocument();
  });

  it('filters incident logs by message text and severity', () => {
    render(<RcaResult rcaRun={buildRcaRun()} />);

    const search = screen.getByRole('searchbox', { name: 'Search incident logs' });
    fireEvent.change(search, { target: { value: 'database' } });
    expect(screen.getByText('Database connection timeout')).toBeInTheDocument();
    expect(screen.queryByText('Request accepted')).not.toBeInTheDocument();

    fireEvent.change(search, { target: { value: '' } });
    fireEvent.change(screen.getByRole('combobox', { name: 'Filter log severity' }), {
      target: { value: 'ERROR' },
    });
    expect(screen.getByText('Database connection timeout')).toBeInTheDocument();
    expect(screen.queryByText('Request accepted')).not.toBeInTheDocument();
  });

  it('opens structured attributes for an individual log entry', () => {
    render(<RcaResult rcaRun={buildRcaRun()} />);

    fireEvent.click(screen.getByRole('button', {
      name: 'View log details: Database connection timeout',
    }));

    expect(screen.getByRole('heading', { name: 'Log details' })).toBeInTheDocument();
    expect(screen.getByText(/DBConnectionPoolTimeout/)).toBeInTheDocument();
    expect(screen.getByText('production')).toBeInTheDocument();
  });

  it('shows the redacted evidence excerpt when parsed logs are unavailable', () => {
    const run = buildRcaRun();
    run.evidences = [
      {
        id: 'ev-log-legacy',
        type: 'LOG',
        query_template_id: 'legacy_error_logs',
        checksum: 'legacy-checksum',
        redacted_excerpt: 'ERROR legacy raw timeout log',
        freshness: '2026-09-04T04:00:30Z',
      },
    ];

    render(<RcaResult rcaRun={run} />);

    expect(screen.getByText('Raw redacted snapshot')).toBeInTheDocument();
    expect(screen.getByText('ERROR legacy raw timeout log')).toBeInTheDocument();
  });
});
