import { render, screen, fireEvent, within } from '@testing-library/react';
import { describe, it, expect } from 'vitest';
import { AgentReasoningView } from './AgentReasoningView';

describe('AgentReasoningView', () => {
  const mockThoughts = [
    'Bước 1 (Tiếp nhận): Nhận diện cảnh báo HighErrorRate trên order-service',
    'Bước 2 (Lập kế hoạch): Lập kế hoạch điều tra số đo và sự kiện log',
  ];

  const mockToolCalls = [
    {
      tool: 'query_prometheus_metric',
      args: { template_id: 'sample_service_http_requests_total', service: 'order-service' },
      status: 'success',
      summary: "Truy vấn số đo trên Prometheus cho dịch vụ 'order-service'.",
    },
    {
      tool: 'query_loki_logs',
      args: { template_id: 'app_logs', service: 'order-service' },
      status: 'success',
      summary: "Truy vấn luồng logs trên Loki cho dịch vụ 'order-service'.",
    },
  ];

  it('renders reasoning thoughts by default', () => {
    render(
      <AgentReasoningView
        agentThoughts={mockThoughts}
        toolCalls={mockToolCalls}
        model="gpt-4o"
      />
    );

    expect(screen.getByText('Agent Execution Trace')).toBeInTheDocument();
    expect(screen.getByText(/Reasoning steps \(2\)/i)).toBeInTheDocument();
    expect(
      within(screen.getByLabelText('Execution timeline')).getByText(/Tool activity \(2\)/i)
    ).toBeInTheDocument();
    expect(screen.getByText(/Nhận diện cảnh báo HighErrorRate/i)).toBeInTheDocument();
  });

  it('shows tool calls alongside reasoning and toggles parameters', () => {
    render(
      <AgentReasoningView
        agentThoughts={mockThoughts}
        toolCalls={mockToolCalls}
        model="gpt-4o"
      />
    );

    expect(screen.getByText('THOUGHT 01')).toBeInTheDocument();
    expect(screen.getByText('ACTION 01')).toBeInTheDocument();
    expect(screen.getAllByText('OBSERVATION')).toHaveLength(2);
    expect(screen.getByText(/query_prometheus_metric\[template_id=/)).toBeInTheDocument();
    expect(screen.getByText(/query_loki_logs\[template_id=/)).toBeInTheDocument();
    expect(screen.getByText(/HighErrorRate/i)).toBeInTheDocument();

    const paramButtons = screen.getAllByRole('button', { name: /View tool parameters/i });
    fireEvent.click(paramButtons[0]);

    expect(screen.getAllByText(/sample_service_http_requests_total/i)).toHaveLength(2);
  });

  it('formats multi-sentence reasoning as scannable points', () => {
    render(
      <AgentReasoningView
        agentThoughts={[
          'Step 1: Intake alert.',
          'Step 2: Tỷ lệ lỗi đạt 0.91. Độ trễ p95 đạt 2.7 giây. Logs showed a database timeout.',
        ]}
        toolCalls={mockToolCalls}
      />
    );

    const stepDetails = screen.getByRole('list', { name: 'Step 2 details' });
    expect(within(stepDetails).getAllByRole('listitem')).toHaveLength(3);
    expect(within(stepDetails).getByText('Tỷ lệ lỗi đạt 0.91.')).toBeInTheDocument();
    expect(within(stepDetails).getByText('Độ trễ p95 đạt 2.7 giây.')).toBeInTheDocument();
    expect(within(stepDetails).getByText('Logs showed a database timeout.')).toBeInTheDocument();
  });

  it('returns null if no thoughts and no tools are provided', () => {
    const { container } = render(
      <AgentReasoningView agentThoughts={[]} toolCalls={[]} />
    );
    expect(container.firstChild).toBeNull();
  });
});
