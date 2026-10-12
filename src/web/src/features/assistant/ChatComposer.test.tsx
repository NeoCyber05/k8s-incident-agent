import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { ChatComposer } from './ChatComposer';

describe('ChatComposer', () => {
  it('keeps model controls optional for other chat surfaces', () => {
    render(<ChatComposer value="" onChange={vi.fn()} onSubmit={vi.fn()} onCancel={vi.fn()} />);
    expect(screen.getByRole('textbox', { name: 'Tin nhắn / Yêu cầu điều tra' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Gửi yêu cầu' })).toBeDisabled();
  });

  it('does not submit an IME composition and keeps Shift+Enter for a new line', () => {
    const onSubmit = vi.fn();
    render(<ChatComposer value="Kiểm tra" onChange={vi.fn()} onSubmit={onSubmit} onCancel={vi.fn()} />);
    const input = screen.getByRole('textbox', { name: 'Tin nhắn / Yêu cầu điều tra' });

    fireEvent.keyDown(input, { key: 'Enter', isComposing: true });
    expect(onSubmit).not.toHaveBeenCalled();
    fireEvent.keyDown(input, { key: 'Enter', shiftKey: true });
    expect(onSubmit).not.toHaveBeenCalled();
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(onSubmit).toHaveBeenCalledTimes(1);
  });
});
