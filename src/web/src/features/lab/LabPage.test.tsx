import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BrowserRouter } from 'react-router-dom';
import { LabPage } from './LabPage';
import * as labApi from './api';

vi.mock('./api', () => ({
  fetchLabSuites: vi.fn(),
  fetchLabScenarios: vi.fn(),
  startLabRun: vi.fn(),
  fetchLabRun: vi.fn(),
  cancelLabRun: vi.fn(),
  fetchLabApplications: vi.fn(),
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

const mockScenarios = {
  items: [
    {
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
    },
    {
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
    },
  ],
  total: 2,
};

describe('LabPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(labApi.fetchLabSuites).mockResolvedValue(mockSuites);
    vi.mocked(labApi.fetchLabScenarios).mockResolvedValue(mockScenarios);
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
    vi.mocked(labApi.fetchLabRun).mockResolvedValue({
      run_id: 'run-uuid-1234', suite_id: 'aiopslab', scenario_id: 'cpu_hog_social_network',
      application_id: 'social-network', namespace: 'test-social-network',
      telemetry_source: 'aiopslab-cluster', environment: 'production', execution_mode: 'telemetry',
      state: 'RECOVERING', recovery_status: 'PENDING', failure_code: null, alert_id: 'alert-1',
      rca_run_id: 'rca-1', created_at: '2026-09-04T00:00:00Z', updated_at: '2026-09-04T00:01:00Z',
      transitions: [{ state: 'QUEUED', at: '2026-09-04T00:00:00Z' }, { state: 'RECOVERING', at: '2026-09-04T00:01:00Z' }],
    });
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
      </QueryClientProvider>
    );
  };

  it('renders benchmark workspace header, suites and scenarios', async () => {
    renderComponent();

    expect(screen.getByRole('heading', { name: 'Trung tâm mô phỏng' })).toBeInTheDocument();
    expect(await screen.findByRole('combobox', { name: 'Chọn bộ mô phỏng' })).toHaveValue('aiopslab');
    expect(screen.getByRole('option', { name: 'AIOpsLab Suite (2)' })).toBeInTheDocument();
    expect(await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /Social Network CPU Saturation/i })).toBeInTheDocument();
    expect(screen.getByText('hotel-res-1 · misconfiguration')).toBeInTheDocument();
  });

  it('never displays expected root cause or evaluation ground truth', async () => {
    renderComponent();

    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });

    expect(screen.queryByText(/expected_root_cause/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/nguyên nhân kỳ vọng/i)).not.toBeInTheDocument();
  });

  it('allows selecting scenario and viewing facts', async () => {
    renderComponent();

    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });

    const secondScenarioButton = screen.getByRole('tab', { name: /Social Network CPU Saturation/i });
    fireEvent.click(secondScenarioButton);

    expect(await screen.findByText('High CPU utilization in user-service leading to latency spike.')).toBeInTheDocument();
    expect(screen.getByText('user-service')).toBeInTheDocument();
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
  });

  it('displays error message when run fails', async () => {
    vi.mocked(labApi.startLabRun).mockRejectedValueOnce(new Error('Environment format invalid'));

    renderComponent();

    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });

    const runButton = screen.getByRole('button', { name: /kích hoạt benchmark/i });
    fireEvent.click(runButton);

    expect(await screen.findByRole('alert')).toHaveTextContent('Environment format invalid');
  });

  it('shows the persisted lifecycle for a real telemetry run', async () => {
    vi.mocked(labApi.startLabRun).mockResolvedValueOnce({
      run_id: 'run-uuid-1234', accepted: 1, execution_mode: 'telemetry', message: 'Queued.',
    });
    renderComponent();
    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });
    fireEvent.click(screen.getByRole('tab', { name: /Social Network CPU Saturation/i }));
    fireEvent.click(screen.getByRole('button', { name: /kích hoạt benchmark/i }));
    expect(await screen.findByRole('heading', { name: 'RECOVERING' })).toBeInTheDocument();
    expect(screen.getByText('Recovery: PENDING')).toBeInTheDocument();
  });

  it('renders loading and error states for catalogue fetch', async () => {
    vi.mocked(labApi.fetchLabSuites).mockRejectedValueOnce(new Error('Network error'));

    renderComponent();

    expect(await screen.findByRole('alert')).toHaveTextContent(/lỗi tải danh mục benchmark/i);
  });
});
