import { render, screen } from '@testing-library/react';
import { describe, it, expect } from 'vitest';
import { BrowserRouter } from 'react-router-dom';
import { AppLayout } from './AppLayout';

describe('AppLayout', () => {
  it('presents simulations as the top-level product area, not AIOpsLAB', () => {
    render(
      <BrowserRouter>
        <AppLayout />
      </BrowserRouter>
    );

    expect(screen.getByText(/AIOps — Alert & RCA Workspace/i)).toBeInTheDocument();

    const alertsNav = screen.getByRole('link', { name: /sự cố/i });
    expect(alertsNav).toBeInTheDocument();
    expect(alertsNav).toHaveAttribute('href', '/');

    const dashboardNav = screen.getByRole('link', { name: /dashboard/i });
    expect(dashboardNav).toBeInTheDocument();
    expect(dashboardNav).toHaveAttribute('href', '/dashboard');

    const labNav = screen.getByRole('link', { name: /aiopslab/i });
    expect(labNav).toBeInTheDocument();
    expect(labNav).toHaveAttribute('href', '/lab');

    expect(screen.getByText(/live telemetry/i)).toBeInTheDocument();
  });
});
