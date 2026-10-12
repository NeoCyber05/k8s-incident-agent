import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { AgentMessage } from './AgentMessage';
import { ChatComposer } from './ChatComposer';
import { buildMentionPattern, KnownServicesContext } from './serviceMentions';

describe('service mentions', () => {
  it('chips quoted services and distinctive names in prose, but not ordinary words', () => {
    render(
      <KnownServicesContext.Provider value={new Set(['flight-db', 'search'])}>
        <AgentMessage
          variant="answer"
          content={'CPU trên flight-db tăng; `search` chậm nhưng search khác thì không.\n\n```\nflight-db\n```'}
        />
      </KnownServicesContext.Provider>,
    );

    const chips = screen.getAllByTitle(/^Dịch vụ /);
    expect(chips.map((chip) => chip.textContent)).toEqual(['flight-db', 'search']);
    expect(document.querySelector('pre code')?.textContent).toBe('flight-db\n');
  });

  it('skips ambiguous short names when building the prose pattern', () => {
    expect(buildMentionPattern(new Set(['geo', 'rate']))).toBeNull();
    expect('to CB-01 now'.match(buildMentionPattern(new Set(['CB-01']))!)).toEqual(['CB-01']);
  });

  it('fills the composer from a quick prompt without sending it', () => {
    const onChange = vi.fn();
    const onSubmit = vi.fn();
    render(
      <ChatComposer
        value=""
        onChange={onChange}
        onSubmit={onSubmit}
        onCancel={vi.fn()}
        quickPrompts={[{ label: 'Giả thuyết bị loại', prompt: 'Những giả thuyết nào đã bị loại bỏ và vì sao?' }]}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: /Giả thuyết bị loại/ }));
    expect(onChange).toHaveBeenCalledWith('Những giả thuyết nào đã bị loại bỏ và vì sao?');
    expect(onSubmit).not.toHaveBeenCalled();
  });
});
