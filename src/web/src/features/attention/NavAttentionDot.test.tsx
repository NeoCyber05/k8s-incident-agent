import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { AttentionContext, type AttentionContextValue } from './AttentionProvider';
import type { AttentionSummary } from './attentionModel';
import { NavAttentionDot } from './NavAttentionDot';

const summary = (overrides: Partial<AttentionSummary> = {}): AttentionSummary => ({
  items: [],
  total: { real: 0, predictive: 0 },
  byDomain: { its: { real: 0, predictive: 0 }, service: { real: 0, predictive: 0 } },
  ...overrides,
});

function renderDot(scope: 'total' | 'its' | 'service', value: AttentionSummary | null) {
  const context: AttentionContextValue = { summary: value, isError: false, toasts: [], dismissToast: () => undefined };
  return render(
    <AttentionContext.Provider value={context}>
      <NavAttentionDot scope={scope} />
    </AttentionContext.Provider>,
  );
}

describe('NavAttentionDot', () => {
  afterEach(() => cleanup());

  it('renders nothing without a provider', () => {
    const { container } = render(<NavAttentionDot scope="total" />);
    expect(container).toBeEmptyDOMElement();
  });

  it('renders nothing when the scope has no open incidents', () => {
    const { container } = renderDot('its', summary({ total: { real: 2, predictive: 0 } }));
    expect(container).toBeEmptyDOMElement();
  });

  it('shows a red dot with the real count when real incidents exist', () => {
    renderDot('total', summary({ total: { real: 3, predictive: 1 } }));
    const dot = screen.getByRole('img', { name: '3 sự cố, 1 cảnh báo sớm' });
    expect(dot).toHaveTextContent('3');
    expect(dot).not.toHaveClass('is-predictive');
  });

  it('shows an amber dot with the predictive count when only predictions exist', () => {
    renderDot(
      'its',
      summary({ byDomain: { its: { real: 0, predictive: 2 }, service: { real: 0, predictive: 0 } } }),
    );
    const dot = screen.getByRole('img', { name: '2 cảnh báo sớm' });
    expect(dot).toHaveTextContent('2');
    expect(dot).toHaveClass('is-predictive');
  });
});
