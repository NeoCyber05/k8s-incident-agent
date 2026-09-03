import { render, screen } from '@testing-library/react';
import { describe, it, expect } from 'vitest';
import { BrowserRouter } from 'react-router-dom';
import { AppLayout } from './AppLayout';

describe('AppLayout', () => {
  it('renders brand and single top-level navigation items for Sự cố and AIOpsLAB', () => {
    render(
      <BrowserRouter>
        <AppLayout />
      </BrowserRouter>
    );

    expect(screen.getByText(/AIOps — Alert & RCA Workspace/i)).toBeInTheDocument();

    const alertsNav = screen.getByRole('link', { name: /sự cố/i });
    expect(alertsNav).toBeInTheDocument();
    expect(alertsNav).toHaveAttribute('href', '/');

    const labNav = screen.getByRole('link', { name: /aiopslab/i });
    expect(labNav).toBeInTheDocument();
    expect(labNav).toHaveAttribute('href', '/lab');

    expect(screen.getByText(/live telemetry/i)).toBeInTheDocument();
  });
});
