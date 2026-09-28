import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { ServiceMatrixView } from './ServiceMatrixView';

describe('ServiceMatrixView', () => {
  it('matches an application service to the proxy target in its namespace', () => {
    render(<ServiceMatrixView services={[
      { name: 'geo', namespace: 'test-hotel-reservation', type: 'Application service', port: null, status: 'UP', endpoint: '', cpu_cores: 0.125 },
    ]} targets={[
      { instance: '10.0.0.1:15090', job: 'istio-mesh', namespace: 'test-hotel-reservation', pod: 'geo-567cf598cf-r7xtk', health: 'up', scrape_url: 'http://10.0.0.1:15090/stats/prometheus', last_scrape: '', last_duration_ms: 4 },
    ]} />);

    expect(screen.getByText('Hoạt động')).toBeInTheDocument();
    expect(screen.getByText('http://10.0.0.1:15090/stats/prometheus')).toBeInTheDocument();
  });

  it('shows measured CPU without claiming an unobserved application service is down', () => {
    render(<ServiceMatrixView services={[
      { name: 'geo', type: 'Application service', port: null, status: 'UNKNOWN', endpoint: '', cpu_cores: 0.125 },
      { name: 'profile', type: 'Application service', port: null, status: 'UNKNOWN', endpoint: '', cpu_cores: null },
    ]} targets={[]} />);

    expect(screen.getByText('0.1250')).toBeInTheDocument();
    expect(screen.getAllByText('Chưa quan sát').length).toBeGreaterThan(0);
    expect(screen.queryByText('Mất kết nối')).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Mở URL' })).not.toBeInTheDocument();
  });
});
