import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BrowserRouter } from 'react-router-dom';
import { LabPage } from './LabPage';
import * as labApi from './api';
import type { LabRun } from '../../api/types';

vi.mock('./api', () => ({
  fetchLabSuites: vi.fn(),
  fetchLabScenarios: vi.fn(),
  startLabRun: vi.fn(),
  fetchLabRun: vi.fn(),
  cancelLabRun: vi.fn(),
  fetchLabApplications: vi.fn(),
  fetchLabReadiness: vi.fn(),
  fetchServiceStatus: vi.fn(),
  setServiceFailureMode: vi.fn(),
  generateServiceWorkload: vi.fn(),
  fetchPrometheusMetrics: vi.fn(),
}));

const mockSuites = {
  items: [
    {
      suite_id: 'aiopslab',
      name: 'AIOpsLab Suite',
      description: 'Microservice fault injection benchmarks.',
      scenario_count: 2,
    },
  ],
  total: 1,
};

const fixtureScenario = {
  suite_id: 'aiopslab',
  scenario_id: 'misconfig_app_hotel_res',
  public_metadata: {
    name: 'Hotel Reservation Misconfiguration',
    application: 'hotel-reservation',
    problem_id: 'hotel-res-1',
    service: 'frontend',
    environment: 'staging',
    severity: 'critical' as const,
    description: 'Frontend misconfigured database URL causing connection drops.',
    fault_type: 'misconfiguration',
    phase: 'mitigation',
  },
  execution_mode: 'fixture' as const,
  signal_family: 'availability',
  log_type: 'hotel_reservation',
};

const telemetryScenario = {
  suite_id: 'aiopslab',
  scenario_id: 'cpu_hog_social_network',
  public_metadata: {
    name: 'Social Network CPU Saturation',
    application: 'social-network',
    problem_id: 'social-net-2',
    service: 'user-service',
    environment: 'production',
    severity: 'warning' as const,
    description: 'High CPU utilization in user-service leading to latency spike.',
    fault_type: 'resource_hog',
    phase: 'detection',
  },
  execution_mode: 'telemetry' as const,
  signal_family: 'latency',
  log_type: null,
  application_id: 'social-network',
};

const mockScenarios = {
  items: [fixtureScenario, telemetryScenario],
  total: 2,
};

function labRun(overrides: Partial<LabRun> = {}): LabRun {
  return {
    run_id: 'run-uuid-1234',
    suite_id: 'aiopslab',
    scenario_id: 'cpu_hog_social_network',
    application_id: 'social-network',
    namespace: 'test-social-network',
    telemetry_source: 'aiopslab-cluster',
    environment: 'production',
    execution_mode: 'telemetry',
    state: 'RECOVERING',
    recovery_status: 'PENDING',
    failure_code: null,
    alert_id: 'alert-1',
    rca_run_id: 'rca-1',
    created_at: '2026-09-04T00:00:00Z',
    updated_at: '2026-09-04T00:01:00Z',
    transitions: [
      { state: 'QUEUED', at: '2026-09-04T00:00:00Z' },
      { state: 'RECOVERING', at: '2026-09-04T00:01:00Z' },
    ],
    ...overrides,
  };
}

describe('LabPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(labApi.fetchLabSuites).mockResolvedValue(mockSuites);
    vi.mocked(labApi.fetchLabScenarios).mockResolvedValue(mockScenarios);
    vi.mocked(labApi.fetchLabReadiness).mockResolvedValue({
      ready: true,
      runtime: true,
      kubernetes: true,
      code: null,
    });
    vi.mocked(labApi.fetchServiceStatus).mockResolvedValue({
      service: 'sample-service',
      sample_service: { connected: true, url: 'http://localhost:8001', mode: 'normal' },
      prometheus: { connected: true, url: 'http://localhost:9090' },
    });
    vi.mocked(labApi.startLabRun).mockResolvedValue({
      run_id: 'run-uuid-1234',
      accepted: 1,
      execution_mode: 'fixture',
      message: "Lab scenario 'misconfig_app_hotel_res' was accepted for RCA analysis.",
    });
    vi.mocked(labApi.fetchLabRun).mockResolvedValue(labRun());
  });

  const renderComponent = () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    return render(
      <QueryClientProvider client={queryClient}>
        <BrowserRouter>
          <LabPage />
        </BrowserRouter>
      </QueryClientProvider>,
    );
  };

  it('renders the mô phỏng catalogue with fixture provenance and no production proof wording', async () => {
    renderComponent();

    expect(screen.getByRole('heading', { name: 'Mô phỏng' })).toBeInTheDocument();
    expect(await screen.findByText('Fixture benchmark')).toBeInTheDocument();
    expect(screen.queryByText(/sự cố production đã xác nhận/i)).not.toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Chọn bộ mô phỏng' })).toHaveValue('aiopslab');
    expect(screen.getByRole('option', { name: 'AIOpsLab Suite (2)' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Hotel Reservation Misconfiguration' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Social Network CPU Saturation/i })).toBeInTheDocument();
    expect(screen.getByText('hotel-res-1 · misconfiguration')).toBeInTheDocument();
  });

  it('never displays expected root cause or evaluation ground truth', async () => {
    renderComponent();

    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });

    expect(screen.queryByText(/expected_root_cause/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/nguyên nhân kỳ vọng/i)).not.toBeInTheDocument();
  });

  it('allows selecting a scenario and viewing intent, service, fault, and signal profile', async () => {
    renderComponent();

    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });

    const secondScenarioButton = screen.getByRole('button', { name: /Social Network CPU Saturation/i });
    fireEvent.click(secondScenarioButton);

    expect(await screen.findByText('High CPU utilization in user-service leading to latency spike.')).toBeInTheDocument();
    expect(screen.getByText('user-service')).toBeInTheDocument();
    expect(screen.getByText('resource_hog')).toBeInTheDocument();
    expect(screen.getByText('latency')).toBeInTheDocument();
    expect(screen.getByText('Telemetry-backed run')).toBeInTheDocument();
  });

  it('exposes telemetry prerequisites before the run button', async () => {
    renderComponent();

    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });
    fireEvent.click(screen.getByRole('button', { name: /Social Network CPU Saturation/i }));

    const prerequisites = await screen.findByRole('region', { name: /điều kiện tiên quyết/i });
    const runButton = screen.getByRole('button', { name: /kích hoạt benchmark/i });
    expect(prerequisites.compareDocumentPosition(runButton) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(within(prerequisites).getByText(/social-network/i)).toBeInTheDocument();
    expect(runButton).toBeEnabled();
  });

  it('submits a lab run with selected scenario and environment override', async () => {
    renderComponent();

    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });

    const envInput = screen.getByLabelText(/môi trường thực thi/i);
    expect(envInput).toHaveValue('staging');

    fireEvent.change(envInput, { target: { value: 'custom-staging' } });

    const runButton = screen.getByRole('button', { name: /kích hoạt benchmark/i });
    fireEvent.click(runButton);

    await waitFor(() => {
      expect(labApi.startLabRun).toHaveBeenCalledWith({
        suite_id: 'aiopslab',
        scenario_id: 'misconfig_app_hotel_res',
        environment: 'custom-staging',
      });
    });

    expect(await screen.findByText(/kích hoạt thành công/i)).toBeInTheDocument();
    expect(screen.getByText(/run-uuid-1234/i)).toBeInTheDocument();
    expect(screen.getByText('completed')).toHaveAttribute('data-status');
    expect(screen.queryByText(/sự cố production đã xác nhận/i)).not.toBeInTheDocument();
  });

  it('displays error message when run submission fails', async () => {
    vi.mocked(labApi.startLabRun).mockRejectedValueOnce(new Error('Environment format invalid'));

    renderComponent();

    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });

    const runButton = screen.getByRole('button', { name: /kích hoạt benchmark/i });
    fireEvent.click(runButton);

    expect(await screen.findByRole('alert')).toHaveTextContent('Environment format invalid');
  });

  it.each([
    ['QUEUED', 'queued'],
    ['RECOVERING', 'running'],
    ['COMPLETED', 'completed'],
    ['FAILED', 'failed'],
  ] as const)('renders StatusBadge %s as %s for an active telemetry run', async (state, label) => {
    vi.mocked(labApi.startLabRun).mockResolvedValueOnce({
      run_id: 'run-uuid-1234',
      accepted: 1,
      execution_mode: 'telemetry',
      message: 'Queued.',
    });
    vi.mocked(labApi.fetchLabRun).mockResolvedValue(labRun({ state }));

    renderComponent();
    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });
    fireEvent.click(screen.getByRole('button', { name: /Social Network CPU Saturation/i }));
    fireEvent.click(screen.getByRole('button', { name: /kích hoạt benchmark/i }));

    expect(await screen.findByText(label)).toBeInTheDocument();
    expect(screen.getByText(label)).toHaveAttribute('data-status');
    expect(screen.getAllByText('Telemetry-backed run').length).toBeGreaterThan(0);
  });

  it('shows the persisted lifecycle for an active telemetry run', async () => {
    vi.mocked(labApi.startLabRun).mockResolvedValueOnce({
      run_id: 'run-uuid-1234',
      accepted: 1,
      execution_mode: 'telemetry',
      message: 'Queued.',
    });
    renderComponent();
    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });
    fireEvent.click(screen.getByRole('button', { name: /Social Network CPU Saturation/i }));
    fireEvent.click(screen.getByRole('button', { name: /kích hoạt benchmark/i }));

    expect(await screen.findByText('running')).toBeInTheDocument();
    expect(screen.getByText(/PENDING/)).toBeInTheDocument();
    expect(screen.getByText('QUEUED')).toBeInTheDocument();
    expect(screen.getByText('RECOVERING')).toBeInTheDocument();
  });

  it('shows an empty catalogue state', async () => {
    vi.mocked(labApi.fetchLabSuites).mockResolvedValue({ items: [], total: 0 });
    vi.mocked(labApi.fetchLabScenarios).mockResolvedValue({ items: [], total: 0 });

    renderComponent();

    expect(screen.getByRole('heading', { name: 'Mô phỏng' })).toBeInTheDocument();
    expect(await screen.findByText(/không có kịch bản/i)).toBeInTheDocument();
    expect(screen.getByText(/không có kịch bản/i).closest('[role="status"]')).toHaveAttribute(
      'data-state',
      'empty',
    );
  });

  it('shows catalogue API failure with retry', async () => {
    vi.mocked(labApi.fetchLabSuites).mockRejectedValueOnce(new Error('Network error'));

    renderComponent();

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveAttribute('data-state', 'error');
    expect(alert).toHaveTextContent(/lỗi tải danh mục/i);
    expect(alert).toHaveTextContent('Network error');

    vi.mocked(labApi.fetchLabSuites).mockResolvedValue(mockSuites);
    const retry = screen.getByRole('button', { name: /thử lại/i });
    retry.focus();
    expect(retry).toHaveFocus();
    fireEvent.click(retry);

    await waitFor(() => {
      expect(labApi.fetchLabSuites).toHaveBeenCalledTimes(2);
    });
    expect(
      await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' }),
    ).toBeInTheDocument();
  });

  it('blocks a telemetry run when a prerequisite is missing', async () => {
    vi.mocked(labApi.fetchLabScenarios).mockResolvedValue({
      items: [{ ...telemetryScenario, application_id: null }],
      total: 1,
    });

    renderComponent();

    expect(await screen.findByRole('heading', { name: 'Social Network CPU Saturation' })).toBeInTheDocument();
    const prerequisites = screen.getByRole('region', { name: /điều kiện tiên quyết/i });
    expect(within(prerequisites).getByRole('status')).toHaveAttribute('data-state', 'insufficient');
    expect(within(prerequisites).getByText(/thiếu điều kiện tiên quyết/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /kích hoạt benchmark/i })).toBeDisabled();
    expect(labApi.startLabRun).not.toHaveBeenCalled();
  });

  it('blocks telemetry execution and identifies an unavailable runtime', async () => {
    vi.mocked(labApi.fetchLabReadiness).mockResolvedValue({
      ready: false,
      runtime: false,
      kubernetes: false,
      code: 'RUNTIME_UNREACHABLE',
    });

    renderComponent();
    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });
    fireEvent.click(screen.getByRole('button', { name: /Social Network CPU Saturation/i }));

    const prerequisites = await screen.findByRole('region', { name: /điều kiện tiên quyết/i });
    expect(within(prerequisites).getByText(/AIOpsLab runtime/i)).toBeInTheDocument();
    expect(within(prerequisites).getByText(/không kết nối được/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /kích hoạt benchmark/i })).toBeDisabled();
  });

  it('does not announce success when a telemetry run fails', async () => {
    vi.mocked(labApi.startLabRun).mockResolvedValueOnce({
      run_id: 'run-uuid-1234',
      accepted: 1,
      execution_mode: 'telemetry',
      message: 'Queued.',
    });
    vi.mocked(labApi.fetchLabRun).mockResolvedValue(labRun({ state: 'FAILED', failure_code: 'ALERT_TIMEOUT' }));

    renderComponent();
    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });
    fireEvent.click(screen.getByRole('button', { name: /Social Network CPU Saturation/i }));
    fireEvent.click(screen.getByRole('button', { name: /kích hoạt benchmark/i }));

    expect(await screen.findByText('failed')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: /kích hoạt thành công/i })).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { name: /thất bại/i })).toBeInTheDocument();
  });

  it('shows a retryable error when run polling fails', async () => {
    vi.mocked(labApi.startLabRun).mockResolvedValueOnce({
      run_id: 'run-uuid-1234',
      accepted: 1,
      execution_mode: 'telemetry',
      message: 'Queued.',
    });
    vi.mocked(labApi.fetchLabRun).mockRejectedValueOnce(new Error('Run poll failed'));

    renderComponent();
    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });
    fireEvent.click(screen.getByRole('button', { name: /Social Network CPU Saturation/i }));
    fireEvent.click(screen.getByRole('button', { name: /kích hoạt benchmark/i }));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveAttribute('data-state', 'error');
    expect(alert).toHaveTextContent('Run poll failed');
    expect(screen.queryByRole('heading', { name: /kích hoạt thành công/i })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /thử lại/i })).toBeInTheDocument();

    vi.mocked(labApi.fetchLabRun).mockResolvedValue(labRun());
    fireEvent.click(screen.getByRole('button', { name: /thử lại/i }));
    expect(await screen.findByText('running')).toBeInTheDocument();
  });

  it('does not leak a custom environment onto a different scenario after filter change', async () => {
    renderComponent();
    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });

    const envInput = screen.getByLabelText(/môi trường thực thi/i);
    fireEvent.change(envInput, { target: { value: 'custom-staging' } });
    expect(envInput).toHaveValue('custom-staging');

    fireEvent.change(screen.getByRole('combobox', { name: 'Lọc theo chế độ' }), {
      target: { value: 'telemetry' },
    });

    expect(await screen.findByRole('heading', { name: 'Social Network CPU Saturation' })).toBeInTheDocument();
    expect(screen.getByLabelText(/môi trường thực thi/i)).toHaveValue('production');

    fireEvent.click(screen.getByRole('button', { name: /kích hoạt benchmark/i }));
    await waitFor(() => {
      expect(labApi.startLabRun).toHaveBeenCalledWith({
        suite_id: 'aiopslab',
        scenario_id: 'cpu_hog_social_network',
        environment: 'production',
      });
    });
    expect(labApi.startLabRun).not.toHaveBeenCalledWith(
      expect.objectContaining({ environment: 'custom-staging' }),
    );
  });

  it('does not claim the dashboard link applies a filter', async () => {
    vi.mocked(labApi.startLabRun).mockResolvedValueOnce({
      run_id: 'run-uuid-1234',
      accepted: 1,
      execution_mode: 'telemetry',
      message: 'Queued.',
    });
    renderComponent();
    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });
    fireEvent.click(screen.getByRole('button', { name: /Social Network CPU Saturation/i }));
    fireEvent.click(screen.getByRole('button', { name: /kích hoạt benchmark/i }));

    const dashboardLink = await screen.findByRole('link', { name: /mở dashboard/i });
    expect(dashboardLink).toHaveAttribute('href', '/dashboard');
    expect(screen.queryByText(/đã lọc/i)).not.toBeInTheDocument();
  });

  it('presents scenarios as a selectable list rather than an incomplete tab pattern', async () => {
    renderComponent();
    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });

    expect(screen.queryByRole('tablist')).not.toBeInTheDocument();
    expect(screen.queryByRole('tab')).not.toBeInTheDocument();
    expect(screen.getByRole('list', { name: /danh sách kịch bản/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Hotel Reservation Misconfiguration/i })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(screen.getByRole('button', { name: /Social Network CPU Saturation/i })).toHaveAttribute(
      'aria-pressed',
      'false',
    );

    const suiteFilter = screen.getByLabelText(/chọn bộ mô phỏng/i);
    suiteFilter.focus();
    expect(suiteFilter).toHaveFocus();
    const selected = screen.getByRole('button', { name: /Hotel Reservation Misconfiguration/i });
    selected.focus();
    expect(selected).toHaveFocus();
  });
});
