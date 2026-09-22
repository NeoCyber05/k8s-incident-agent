import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { PageHeader } from './PageHeader';
import { StatePanel } from './StatePanel';
import { StatusBadge } from './StatusBadge';
import { StatusSummary } from './StatusSummary';
import { Toolbar } from './Toolbar';

describe('shared operations primitives', () => {
  it('renders a semantic page heading, description, and action content', () => {
    render(
      <PageHeader
        eyebrow="Operations"
        title="Service health"
        description="Review the current operating picture."
        actions={<button type="button">Refresh</button>}
      />,
    );

    expect(screen.getByRole('heading', { level: 1, name: 'Service health' })).toBeInTheDocument();
    expect(screen.getByText('Operations')).toBeInTheDocument();
    expect(screen.getByText('Review the current operating picture.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Refresh' })).toBeInTheDocument();
  });

  it('uses an alert role for error states and a status role for other states', () => {
    const { rerender } = render(<StatePanel state="error" title="Telemetry unavailable" />);
    expect(screen.getByRole('alert')).toHaveTextContent('Telemetry unavailable');

    rerender(<StatePanel state="loading" title="Loading telemetry" />);
    expect(screen.getByRole('status')).toHaveTextContent('Loading telemetry');
  });

  it('communicates status through text and tone data attributes', () => {
    render(<StatusBadge tone="warning">Investigating</StatusBadge>);
    const badge = screen.getByText('Investigating');
    expect(badge).toHaveAttribute('data-tone', 'warning');
    expect(badge).toHaveAttribute('data-status', 'warning');
  });

  it('renders labeled summary values without owning data access', () => {
    render(
      <StatusSummary
        items={[
          { label: 'Open', value: '4' },
          { label: 'Last updated', value: '08:30', className: 'mono' },
        ]}
      />,
    );
    expect(screen.getByText('Open')).toBeInTheDocument();
    expect(screen.getByText('4')).toBeInTheDocument();
    expect(screen.getByText('08:30')).toHaveClass('mono');
  });

  it('keeps toolbar content presentational', () => {
    render(<Toolbar><span>Filters</span><button type="button">Apply</button></Toolbar>);
    expect(screen.getByText('Filters')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Apply' })).toBeInTheDocument();
  });
});
