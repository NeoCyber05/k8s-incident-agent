import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import { ModelPicker, sanitizeConnectionName } from './ModelPicker';
import type { ChatModelOptions } from './types';

const options: ChatModelOptions = {
  items: [
    {
      connection_id: 'gemini',
      name: 'Ops Gemini',
      provider: 'gemini',
      default_model: 'gemini-flash',
      models_source: 'catalog',
      models_updated_at: null,
      models: [{ id: 'gemini-pro', name: 'Gemini Pro', vendor: 'Google', kind: 'chat' }],
    },
    {
      connection_id: 'gateway',
      name: 'Private Gateway',
      provider: 'openai_compatible',
      default_model: 'qwen-chat',
      models_source: 'remote',
      models_updated_at: null,
      models: [{ id: 'qwen-chat', name: 'Qwen Chat', vendor: 'Qwen', kind: 'chat' }],
    },
  ],
  assistant_default: {
    purpose: 'assistant',
    connection_id: null,
    connection_name: 'Môi trường',
    provider: 'litellm',
    requested_model: 'env-model',
    response_models: [],
    selection_source: 'environment',
    connection_revision: null,
    binding_revision: null,
    resolved_at: '2026-10-11T00:00:00Z',
    invocation_status: 'not_called',
  },
};

describe('ModelPicker', () => {
  it('shows the system default cleanly and selects model from grouped provider popover', () => {
    const onChange = vi.fn();
    render(
      <MemoryRouter>
        <ModelPicker value={null} options={options} onChange={onChange} />
      </MemoryRouter>,
    );

    // Initial button displays clean default model title
    expect(screen.getByText('env-model')).toBeInTheDocument();
    expect(screen.getByText('Môi trường')).toBeInTheDocument();

    // Click trigger to open popover
    fireEvent.click(screen.getByRole('button', { name: /env-model/ }));
    expect(screen.getByText('Chọn model')).toBeInTheDocument();

    // Group headers for providers are clearly visible
    expect(screen.getByText('Ops Gemini')).toBeInTheDocument();
    expect(screen.getByText('Private Gateway')).toBeInTheDocument();

    // Select a model under Ops Gemini
    fireEvent.click(screen.getByRole('button', { name: /Gemini Pro/ }));
    expect(onChange).toHaveBeenCalledWith({ connection_id: 'gemini', model: 'gemini-pro' });
  });

  it('filters models using the search input', () => {
    const onChange = vi.fn();
    render(
      <MemoryRouter>
        <ModelPicker value={null} options={options} onChange={onChange} />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole('button', { name: /env-model/ }));
    const searchInput = screen.getByPlaceholderText(/Search \/ Tìm model/);

    fireEvent.change(searchInput, { target: { value: 'qwen' } });
    expect(screen.getByText('Qwen Chat')).toBeInTheDocument();
    expect(screen.queryByText('Gemini Pro')).not.toBeInTheDocument();
  });

  it('resets model override when choosing inherited default and excludes embedding models', () => {
    const onChange = vi.fn();
    const withEmbedding: ChatModelOptions = {
      ...options,
      items: [
        {
          ...options.items[0],
          models: [
            ...options.items[0].models,
            { id: 'embed-v1', name: 'Embedding Text', vendor: null, kind: 'embedding' },
          ],
        },
      ],
    };
    render(
      <MemoryRouter>
        <ModelPicker
          value={{ connection_id: 'gemini', model: 'gemini-pro' }}
          options={withEmbedding}
          onChange={onChange}
        />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole('button', { name: /Gemini Pro/ }));
    expect(screen.queryByText('Embedding Text')).not.toBeInTheDocument();

    // Choose System default
    fireEvent.click(screen.getByRole('button', { name: /Mặc định \(env-model\)/ }));
    expect(onChange).toHaveBeenCalledWith(null);
  });

  it('sanitizes legacy tech string like "Kết nối chuyển từ cấu hình cũ"', () => {
    expect(sanitizeConnectionName('Kết nối chuyển từ cấu hình cũ', 'openai_compatible')).toBe(
      'Custom Gateway',
    );
    expect(sanitizeConnectionName('cấu hình cũ', 'gemini')).toBe('Google Gemini');
    expect(sanitizeConnectionName('Cổng AI Sản Xuất', 'openai_compatible')).toBe('Cổng AI Sản Xuất');
  });

  it('supports custom model ID input', () => {
    const onChange = vi.fn();
    render(
      <MemoryRouter>
        <ModelPicker
          value={{ connection_id: 'gemini', model: 'gemini-pro' }}
          options={options}
          onChange={onChange}
        />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole('button', { name: /Gemini Pro/ }));
    fireEvent.click(screen.getByRole('button', { name: /Nhập model ID tùy chỉnh/ }));

    const input = screen.getByPlaceholderText(/Nhập ID model/);
    fireEvent.change(input, { target: { value: 'gemini-2.0-flash-exp' } });
    fireEvent.click(screen.getByRole('button', { name: 'Áp dụng' }));

    expect(onChange).toHaveBeenCalledWith({
      connection_id: 'gemini',
      model: 'gemini-2.0-flash-exp',
    });
  });
});
