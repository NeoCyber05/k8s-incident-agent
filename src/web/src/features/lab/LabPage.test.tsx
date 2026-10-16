import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { LabPage } from './LabPage';
import * as labApi from './api';
import type { LabRun } from '../../api/types';

vi.mock('./api', () => ({
  fetchLabSuites: vi.fn(),
  fetchLabScenarios: vi.fn(),
  startLabRun: vi.fn(),
  fetchLabRun: vi.fn(),
  fetchActiveLabRuns: vi.fn(),
  fetchScenarioReadiness: vi.fn(),
  recoverLabRun: vi.fn(),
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
    {
      suite_id: 'iot-demo',
      name: 'ITS Demo',
      description: 'Physical-world ITS narratives.',
      scenario_count: 1,
    },
  ],
  total: 2,
};

const firstTelemetryScenario = {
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
  execution_mode: 'telemetry' as const,
  signal_family: 'availability',
  log_type: 'hotel_reservation',
  application_id: 'hotel-reservation',
  explanation: {
    context: 'Hotel reservation frontend reads a database connection string from config.',
    normal_behavior: 'Frontend connects to the database and serves reservation pages normally.',
    injected_change: 'The database URL is rewritten to an unreachable host.',
    expected_sequence: ['Kết nối database thất bại', 'Alert được tạo', 'RCA xác định misconfiguration'],
    evidence_to_watch: ['Tỷ lệ lỗi 5xx tăng'],
    recovery_steps: ['Khôi phục URL database đúng'],
    success_criteria: ['Tỷ lệ lỗi trở lại mức bình thường'],
  },
};

const secondTelemetryScenario = {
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

const iotScenario = {
  suite_id: 'iot-demo',
  scenario_id: 'collector_gap',
  public_metadata: {
    name: 'Camera Collector Gap',
    application: 'its-field',
    problem_id: 'iot-1',
    service: 'collector-05',
    environment: 'field',
    severity: 'warning' as const,
    description: 'An IoT collector stops reporting for camera cabinet CAM-05.',
    fault_type: 'collector_gap',
    phase: 'detection',
  },
  execution_mode: 'telemetry' as const,
  signal_family: 'availability',
  log_type: null,
  domain: 'iot' as const,
  runtime_kind: 'its_simulator' as const,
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
    domain: 'cloud',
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
    vi.mocked(labApi.fetchLabScenarios).mockImplementation(async (suiteId?: string) => {
      if (suiteId === 'iot-demo') {
        return { items: [iotScenario], total: 1 };
      }
      return { items: [firstTelemetryScenario, secondTelemetryScenario], total: 2 };
    });
    vi.mocked(labApi.fetchLabReadiness).mockResolvedValue({
      ready: true,
      runtime: true,
      kubernetes: true,
      code: null,
    });
    vi.mocked(labApi.fetchScenarioReadiness).mockResolvedValue({
      ready: true,
      checks: [{ key: 'iot_target_resolved', met: true, message: 'resolved CAM-05' }],
    });
    vi.mocked(labApi.fetchServiceStatus).mockResolvedValue({
      service: 'sample-service',
      sample_service: { connected: true, url: 'http://localhost:8001', mode: 'normal' },
      prometheus: { connected: true, url: 'http://localhost:9090' },
    });
    vi.mocked(labApi.startLabRun).mockResolvedValue({
      run_id: 'run-uuid-1234',
      accepted: 1,
      execution_mode: 'telemetry',
      message: "Lab scenario 'misconfig_app_hotel_res' was accepted for RCA analysis.",
    });
    vi.mocked(labApi.fetchLabRun).mockResolvedValue(labRun());
    vi.mocked(labApi.fetchActiveLabRuns).mockResolvedValue({ items: [], total: 0 });
  });

  const renderComponent = (initialPath = '/lab') => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    return render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={[initialPath]}>
          <Routes>
            <Route path="/lab" element={<LabPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );
  };

  it.each(['QUEUED', 'INJECTED', 'FAILED'])('stops %s runs, including failed runs that still own the simulator', async (state) => {
    const run = labRun({ state, ...(state === 'FAILED' ? { cleanup_required: true } : {}) });
    vi.mocked(labApi.fetchLabRun).mockResolvedValue(run);
    vi.mocked(labApi.cancelLabRun).mockImplementation(async () => {
      const recovering = { ...run, state: 'RECOVERING' };
      vi.mocked(labApi.fetchLabRun).mockResolvedValue(recovering);
      return recovering;
    });
    renderComponent('/lab?run=run-uuid-1234');
    fireEvent.click(await screen.findByRole('button', { name: 'Dừng mô phỏng' }));
    await waitFor(() => expect(labApi.cancelLabRun).toHaveBeenCalledWith(run.run_id));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Dừng mô phỏng' })).toBeDisabled());
    expect(screen.getByText(/Đang khôi phục và kiểm tra/)).toBeInTheDocument();
  });

  it('shows the simulator owner even while a different failed run is selected and allows retrying stop', async () => {
    const owner = labRun({ run_id: 'blocked-owner', scenario_id: 'cabinet-power', domain: 'iot', state: 'FAILED', cleanup_required: true });
    vi.mocked(labApi.fetchActiveLabRuns).mockResolvedValue({ items: [owner], total: 1 });
    vi.mocked(labApi.fetchLabRun).mockResolvedValue(labRun({ state: 'FAILED', domain: 'iot' }));
    vi.mocked(labApi.cancelLabRun).mockRejectedValueOnce(new Error('Không kết nối được simulator'));
    renderComponent('/lab?run=run-uuid-1234');
    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });
    expect(await screen.findByText('blocked-owner')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Inject kịch bản này/ })).toBeEnabled();
    fireEvent.change(screen.getByLabelText('Chọn bộ mô phỏng'), { target: { value: 'iot-demo' } });
    await screen.findByRole('heading', { name: 'Camera Collector Gap' });
    expect(await screen.findByText('blocked-owner')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Inject kịch bản này/ })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Dừng mô phỏng' }));
    expect(await screen.findByText('Không kết nối được simulator')).toBeInTheDocument();
    vi.mocked(labApi.cancelLabRun).mockImplementationOnce(async () => {
      vi.mocked(labApi.fetchActiveLabRuns).mockResolvedValue({ items: [], total: 0 });
      return { ...owner, state: 'RECOVERING' };
    });
    fireEvent.click(screen.getByRole('button', { name: 'Dừng mô phỏng' }));
    await waitFor(() => expect(labApi.cancelLabRun).toHaveBeenLastCalledWith('blocked-owner'));
    await waitFor(() => expect(screen.getByRole('button', { name: /Inject kịch bản này/ })).toBeEnabled());
  });

  it('keeps polling terminal owners until cleanup releases the simulator', async () => {
    const owner = labRun({ state: 'FAILED', cleanup_required: true });
    vi.mocked(labApi.fetchLabRun).mockResolvedValueOnce(owner).mockResolvedValue(labRun({ state: 'FAILED', cleanup_required: false }));
    renderComponent('/lab?run=run-uuid-1234');
    expect(await screen.findByRole('button', { name: 'Dừng mô phỏng' })).toBeEnabled();
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Dừng mô phỏng' })).not.toBeInTheDocument(), { timeout: 4000 });
    expect(vi.mocked(labApi.fetchActiveLabRuns).mock.calls.length).toBeGreaterThan(1);
  });

  it('blocks IoT starts when simulator ownership cannot be checked', async () => {
    vi.mocked(labApi.fetchActiveLabRuns).mockRejectedValue(new Error('Simulator không phản hồi'));
    renderComponent();
    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });
    fireEvent.change(screen.getByLabelText('Chọn bộ mô phỏng'), { target: { value: 'iot-demo' } });
    await screen.findByRole('heading', { name: 'Camera Collector Gap' });
    expect(await screen.findByText('Không kiểm tra được phiên mô phỏng')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Inject kịch bản này/ })).toBeDisabled();
  });

  it('keeps Cloud usable while simulator ownership is unavailable and blocks IoT starts', async () => {
    vi.mocked(labApi.fetchActiveLabRuns).mockResolvedValue({ items: [], total: 0, simulator_error: 'Simulator offline' });
    renderComponent();
    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });
    expect(await screen.findByText('Simulator offline')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Inject kịch bản này/ })).toBeEnabled();
    fireEvent.change(screen.getByLabelText('Chọn bộ mô phỏng'), { target: { value: 'iot-demo' } });
    await screen.findByRole('heading', { name: 'Camera Collector Gap' });
    expect(screen.getByRole('button', { name: /Inject kịch bản này/ })).toBeDisabled();
  });

  it('can stop an IoT owner from the Cloud catalogue without fetching an undefined tracked run', async () => {
    const owner = labRun({ domain: 'iot', state: 'FAILED', cleanup_required: true });
    vi.mocked(labApi.fetchActiveLabRuns).mockResolvedValue({ items: [owner], total: 1 });
    vi.mocked(labApi.cancelLabRun).mockImplementationOnce(async () => {
      vi.mocked(labApi.fetchActiveLabRuns).mockResolvedValue({ items: [], total: 0 });
      return { ...owner, state: 'RECOVERING' };
    });
    renderComponent();
    fireEvent.click(await screen.findByRole('button', { name: 'Dừng mô phỏng' }));
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Dừng mô phỏng' })).not.toBeInTheDocument());
    expect(labApi.fetchLabRun).not.toHaveBeenCalled();
  });

  it('allows retrying stop after requested recovery fails and leaves the terminal owner locked', async () => {
    const owner = labRun({ domain: 'iot', state: 'FAILED', cleanup_required: true, recovery_requested: true });
    vi.mocked(labApi.fetchActiveLabRuns).mockResolvedValue({ items: [owner], total: 1 });
    vi.mocked(labApi.fetchLabRun).mockResolvedValue(owner);
    vi.mocked(labApi.cancelLabRun).mockResolvedValue({ ...owner, state: 'RECOVERING' });
    renderComponent('/lab?run=run-uuid-1234');
    const stopButton = await screen.findByRole('button', { name: 'Dừng mô phỏng' });
    expect(stopButton).toBeEnabled();
    fireEvent.click(stopButton);
    await waitFor(() => expect(labApi.cancelLabRun).toHaveBeenCalledWith(owner.run_id));
  });

  it('renders the mô phỏng catalogue without production proof wording', async () => {
    renderComponent();

    expect(screen.getByRole('heading', { name: 'Mô phỏng' })).toBeInTheDocument();
    expect(screen.queryByText(/sự cố production đã xác nhận/i)).not.toBeInTheDocument();
    expect(await screen.findByRole('combobox', { name: 'Chọn bộ mô phỏng' })).toHaveValue('aiopslab');
    expect(await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' })).toBeInTheDocument();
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
    expect(screen.getAllByText('Cloud lab thật').length).toBeGreaterThan(0);
  });

  it('shows the scenario story/explanation before the start control, when the scenario has one', async () => {
    renderComponent();

    const heading = await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });
    const story = await screen.findByRole('region', { name: /diễn giải kịch bản/i });
    const runButton = screen.getByRole('button', { name: /inject kịch bản này/i });

    expect(within(story).getByText(/thất bại kết nối database|kết nối database thất bại/i)).toBeInTheDocument();
    expect(story.compareDocumentPosition(runButton) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(heading).toBeInTheDocument();
  });

  it('submits a lab run with the selected scenario, an idempotency key, and hold_for_demo', async () => {
    renderComponent();

    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });

    const runButton = screen.getByRole('button', { name: /inject kịch bản này/i });
    fireEvent.click(runButton);

    await waitFor(() => {
      expect(labApi.startLabRun).toHaveBeenCalledWith(
        expect.objectContaining({
          suite_id: 'aiopslab',
          scenario_id: 'misconfig_app_hotel_res',
          idempotency_key: expect.any(String),
          hold_for_demo: true,
        }),
      );
    });
  });

  it('injects only the selected telemetry scenario from the single primary start control', async () => {
    renderComponent();

    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });
    fireEvent.click(screen.getByRole('button', { name: /Social Network CPU Saturation/i }));

    const injectButton = screen.getByRole('button', { name: /inject kịch bản này/i });
    fireEvent.click(injectButton);

    await waitFor(() => {
      expect(labApi.startLabRun).toHaveBeenCalledWith(
        expect.objectContaining({
          suite_id: 'aiopslab',
          scenario_id: 'cpu_hog_social_network',
          idempotency_key: expect.any(String),
        }),
      );
    });
  });

  it('exposes telemetry prerequisites below the visible inject control', async () => {
    renderComponent();

    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });
    fireEvent.click(screen.getByRole('button', { name: /Social Network CPU Saturation/i }));

    const prerequisites = screen.getByRole('region', { name: /điều kiện tiên quyết/i });
    expect(within(prerequisites).getByText(/ứng dụng đã đăng ký/i)).toBeInTheDocument();
    expect(within(prerequisites).getByText(/môi trường thực thi/i)).toBeInTheDocument();
    expect(within(prerequisites).getByText(/aiopslab runtime/i)).toBeInTheDocument();
    expect(within(prerequisites).getByText(/cụm kubernetes/i)).toBeInTheDocument();
    expect(within(prerequisites).getByText('social-network')).toBeInTheDocument();
    expect(within(prerequisites).getByText('production')).toBeInTheDocument();
  });

  it('displays error message when run submission fails', async () => {
    vi.mocked(labApi.startLabRun).mockRejectedValueOnce(new Error('Benchmark cluster unavailable'));
    renderComponent();

    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });
    const runButton = screen.getByRole('button', { name: /inject kịch bản này/i });
    fireEvent.click(runButton);

    expect(await screen.findByText('Benchmark cluster unavailable')).toBeInTheDocument();
  });

  it('retries a failed submission with the same idempotency key for the same scenario', async () => {
    vi.mocked(labApi.startLabRun).mockRejectedValueOnce(new Error('Transient submission error'));
    renderComponent();

    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });
    const runButton = screen.getByRole('button', { name: /inject kịch bản này/i });
    fireEvent.click(runButton);

    await screen.findByText('Transient submission error');
    const firstCallKey = vi.mocked(labApi.startLabRun).mock.calls[0][0].idempotency_key;

    vi.mocked(labApi.startLabRun).mockResolvedValueOnce({
      run_id: 'run-uuid-1234', accepted: 1, execution_mode: 'telemetry', message: 'OK.',
    });
    fireEvent.click(runButton);

    await waitFor(() => {
      expect(vi.mocked(labApi.startLabRun).mock.calls.length).toBe(2);
      expect(vi.mocked(labApi.startLabRun).mock.calls[1][0].idempotency_key).toBe(firstCallKey);
    });
  });

  it('shows the persisted lifecycle for an active telemetry run', async () => {
    vi.mocked(labApi.startLabRun).mockResolvedValueOnce({
      run_id: 'run-uuid-1234',
      accepted: 1,
      execution_mode: 'telemetry',
      message: 'Benchmark queued.',
    });
    renderComponent();

    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });
    fireEvent.click(screen.getByRole('button', { name: /Social Network CPU Saturation/i }));
    fireEvent.click(screen.getByRole('button', { name: /inject kịch bản này/i }));

    expect(await screen.findByText('running')).toBeInTheDocument();
    expect(screen.getByText('Đang dừng và khôi phục mô phỏng')).toBeInTheDocument();
    expect(screen.getByText(/Benchmark queued\./)).toBeInTheDocument();
    expect(screen.getByText('Khôi phục: PENDING')).toBeInTheDocument();
    expect(screen.getByText('QUEUED')).toBeInTheDocument();
  });

  it.each([
    ['WAITING_FOR_TARGET', 'Đang chờ thiết bị hoặc dịch vụ sẵn sàng'],
    ['VERIFYING_BASELINE', 'Đang kiểm tra dữ liệu ban đầu'],
  ])('shows the actual preparation phase for %s', async (state, title) => {
    vi.mocked(labApi.fetchLabRun).mockResolvedValue(labRun({ state }));
    renderComponent('/lab?run=run-uuid-1234');
    expect(await screen.findByRole('heading', { name: title })).toBeInTheDocument();
  });

  it('shows the observed timeline and evidence alongside the raw transition log', async () => {
    const activeWithEvidence = labRun({
      progress: [
        {
          key: 'baseline_established',
          status: 'observed',
          at: '2026-10-11T12:00:00Z',
          explanation: 'Đã xác lập baseline bình thường',
          evidence_refs: ['metrics:user-service'],
        },
      ],
      observations: {
        baseline: {
          captured_at: '2026-10-11T12:00:00Z',
          samples: [{ key: 'cpu_usage', value: 0.15, observed_at: '2026-10-11T12:00:00Z', source: 'prometheus', normal: true }],
          complete: true,
          normal: true,
        },
        current: {
          captured_at: '2026-10-11T12:01:00Z',
          samples: [{ key: 'cpu_usage', value: 0.95, observed_at: '2026-10-11T12:01:00Z', source: 'prometheus', normal: false }],
          complete: true,
          normal: false,
        },
        recovery: [],
      },
    });
    vi.mocked(labApi.startLabRun).mockResolvedValueOnce({
      run_id: 'run-uuid-1234', accepted: 1, execution_mode: 'telemetry', message: 'Queued.',
    });
    vi.mocked(labApi.fetchLabRun).mockResolvedValue(activeWithEvidence);

    renderComponent();
    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });
    fireEvent.click(screen.getByRole('button', { name: /Social Network CPU Saturation/i }));
    fireEvent.click(screen.getByRole('button', { name: /inject kịch bản này/i }));

    expect(await screen.findByRole('list', { name: /dòng thời gian mô phỏng/i })).toBeInTheDocument();
    expect(screen.getByText('Đã xác lập baseline bình thường')).toBeInTheDocument();
    expect(screen.getByRole('region', { name: /chứng cứ quan sát/i })).toBeInTheDocument();
    expect(screen.getByText('cpu_usage')).toBeInTheDocument();
  });

  it('starts a manual investigation run that keeps the fault for the operator', async () => {
    renderComponent();

    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });
    fireEvent.click(screen.getByRole('button', { name: /Social Network CPU Saturation/i }));

    const manualCheckbox = screen.getByRole('checkbox', { name: /điều tra thủ công/i });
    fireEvent.click(manualCheckbox);

    const injectButton = screen.getByRole('button', { name: /inject kịch bản này/i });
    fireEvent.click(injectButton);

    await waitFor(() => {
      expect(labApi.startLabRun).toHaveBeenCalledWith(
        expect.objectContaining({
          suite_id: 'aiopslab',
          scenario_id: 'cpu_hog_social_network',
          manual_investigation: true,
        }),
      );
    });
  });

  it('resumes a held manual run after reload and lets the operator recover it', async () => {
    const heldRun = labRun({
      state: 'AWAITING_MANUAL_RECOVERY',
      manual_investigation: true,
      manual_hold_seconds: 600,
      transitions: [
        { state: 'QUEUED', at: '2026-09-04T00:00:00Z' },
        { state: 'INJECTED', at: '2026-09-04T00:01:00Z' },
        { state: 'AWAITING_MANUAL_RECOVERY', at: '2026-09-04T00:02:00Z' },
      ],
    });
    vi.mocked(labApi.fetchLabRun).mockResolvedValue(heldRun);

    renderComponent('/lab?run=run-uuid-1234');

    expect(await screen.findByText('held')).toBeInTheDocument();
    expect(screen.getByText('Lỗi đang được giữ để điều tra')).toBeInTheDocument();

    const recoverButton = screen.getByRole('button', { name: 'Dừng mô phỏng' });
    fireEvent.click(recoverButton);

    await waitFor(() => {
      expect(labApi.cancelLabRun).toHaveBeenCalledWith('run-uuid-1234');
    });
  });

  it('keeps recovery visibly "in progress" after khôi phục is merely accepted, not completed', async () => {
    const heldRun = labRun({
      state: 'AWAITING_MANUAL_RECOVERY',
      manual_investigation: true,
      recovery_requested: true,
      recovery_status: 'PENDING',
    });
    vi.mocked(labApi.fetchLabRun).mockResolvedValue(heldRun);

    renderComponent('/lab?run=run-uuid-1234');

    expect(await screen.findByText('held')).toBeInTheDocument();
    const recoverButton = screen.getByRole('button', { name: 'Dừng mô phỏng' });
    expect(recoverButton).toBeDisabled();
    expect(screen.getByText('Khôi phục: PENDING')).toBeInTheDocument();
  });

  it('shows an empty catalogue state', async () => {
    vi.mocked(labApi.fetchLabSuites).mockResolvedValue({ items: [], total: 0 });
    vi.mocked(labApi.fetchLabScenarios).mockResolvedValue({ items: [], total: 0 });

    renderComponent();

    expect(await screen.findByText('Không có kịch bản')).toBeInTheDocument();
  });

  it('shows catalogue API failure with retry', async () => {
    vi.mocked(labApi.fetchLabSuites).mockRejectedValueOnce(new Error('Network error'));
    renderComponent();

    expect(await screen.findByText('Lỗi tải danh mục mô phỏng')).toBeInTheDocument();
    expect(screen.getByText('Network error')).toBeInTheDocument();

    vi.mocked(labApi.fetchLabSuites).mockResolvedValue(mockSuites);
    const retryButton = screen.getByRole('button', { name: /thử lại/i });
    fireEvent.click(retryButton);

    await waitFor(() => {
      expect(labApi.fetchLabSuites).toHaveBeenCalledTimes(2);
    });
  });

  it('blocks a telemetry run when a prerequisite is missing', async () => {
    const unreadyScenario = {
      ...secondTelemetryScenario,
      scenario_id: 'unregistered_app_scenario',
      application_id: null,
    };
    vi.mocked(labApi.fetchLabScenarios).mockResolvedValue({
      items: [firstTelemetryScenario, unreadyScenario],
      total: 2,
    });
    renderComponent();

    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });
    fireEvent.click(screen.getByRole('button', { name: /Social Network CPU Saturation/i }));

    const injectButton = screen.getByRole('button', { name: /inject kịch bản này/i });
    expect(injectButton).toBeDisabled();
    expect(screen.getByText('Thiếu điều kiện tiên quyết')).toBeInTheDocument();
  });

  it('blocks telemetry execution and identifies an unavailable runtime', async () => {
    vi.mocked(labApi.fetchLabReadiness).mockResolvedValue({
      ready: false,
      runtime: false,
      kubernetes: false,
      code: 'RUNTIME_UNAVAILABLE',
    });
    renderComponent();

    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });
    fireEvent.click(screen.getByRole('button', { name: /Social Network CPU Saturation/i }));

    const injectButton = screen.getByRole('button', { name: /inject kịch bản này/i });
    expect(injectButton).toBeDisabled();
    expect(screen.getAllByText('Không kết nối được').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Chưa sẵn sàng').length).toBeGreaterThan(0);
  });

  it('gives a domain-specific disable reason for an unready IoT scenario, not an AIOpsLab/Kubernetes one', async () => {
    vi.mocked(labApi.fetchScenarioReadiness).mockResolvedValue({
      ready: false,
      checks: [{ key: 'iot_target_resolved', met: false, message: 'Không tìm thấy thiết bị CAM-05 trong bộ mô phỏng ITS' }],
    });
    renderComponent();

    const suiteSelect = await screen.findByRole('combobox', { name: 'Chọn bộ mô phỏng' });
    fireEvent.change(suiteSelect, { target: { value: 'iot-demo' } });
    fireEvent.click(await screen.findByRole('button', { name: /Camera Collector Gap/i }));

    const prerequisites = await screen.findByRole('region', { name: /điều kiện tiên quyết/i });
    expect(within(prerequisites).getByText(/không tìm thấy thiết bị cam-05/i)).toBeInTheDocument();
    expect(within(prerequisites).queryByText(/Cụm Kubernetes/i)).not.toBeInTheDocument();
    expect(within(prerequisites).queryByText(/AIOpsLab runtime/i)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /inject kịch bản này/i })).toBeDisabled();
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
    fireEvent.click(screen.getByRole('button', { name: /inject kịch bản này/i }));

    expect(await screen.findByText('failed')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: /kích hoạt thành công/i })).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { name: /thất bại/i })).toBeInTheDocument();
  });

  it('resolves to a completed heading once the backend reports COMPLETED', async () => {
    vi.mocked(labApi.startLabRun).mockResolvedValueOnce({
      run_id: 'run-uuid-1234', accepted: 1, execution_mode: 'telemetry', message: 'Queued.',
    });
    vi.mocked(labApi.fetchLabRun).mockResolvedValue(labRun({ state: 'COMPLETED', recovery_status: 'SUCCEEDED' }));

    renderComponent();
    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });
    fireEvent.click(screen.getByRole('button', { name: /Social Network CPU Saturation/i }));
    fireEvent.click(screen.getByRole('button', { name: /inject kịch bản này/i }));

    expect(await screen.findByRole('heading', { name: /kích hoạt thành công/i })).toBeInTheDocument();
    expect(screen.getByText('completed')).toBeInTheDocument();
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
    fireEvent.click(screen.getByRole('button', { name: /inject kịch bản này/i }));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveAttribute('data-state', 'error');
    expect(alert).toHaveTextContent('Run poll failed');
    expect(screen.queryByRole('heading', { name: /kích hoạt thành công/i })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /thử lại/i })).toBeInTheDocument();

    vi.mocked(labApi.fetchLabRun).mockResolvedValue(labRun());
    fireEvent.click(screen.getByRole('button', { name: /thử lại/i }));
    expect(await screen.findByText('running')).toBeInTheDocument();
  });

  it('does not leak an environment onto a different scenario after selection change', async () => {
    renderComponent();
    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });

    fireEvent.click(screen.getByRole('button', { name: /Social Network CPU Saturation/i }));

    expect(await screen.findByRole('heading', { name: 'Social Network CPU Saturation' })).toBeInTheDocument();
    expect(within(screen.getByRole('region', { name: /điều kiện tiên quyết/i })).getByText('production')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /inject kịch bản này/i }));
    await waitFor(() => {
      expect(labApi.startLabRun).toHaveBeenCalledWith(
        expect.objectContaining({
          suite_id: 'aiopslab',
          scenario_id: 'cpu_hog_social_network',
          environment: 'production',
        }),
      );
    });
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
    fireEvent.click(screen.getByRole('button', { name: /inject kịch bản này/i }));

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

  it('switches between suites without exposing scenarios from the other domain', async () => {
    renderComponent();

    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });
    expect(screen.queryByRole('button', { name: /Camera Collector Gap/i })).not.toBeInTheDocument();

    const suiteSelect = screen.getByRole('combobox', { name: 'Chọn bộ mô phỏng' });
    fireEvent.change(suiteSelect, { target: { value: 'iot-demo' } });

    expect(await screen.findByRole('heading', { name: 'Camera Collector Gap' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Hotel Reservation Misconfiguration/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Social Network CPU Saturation/i })).not.toBeInTheDocument();
    expect(suiteSelect).toHaveValue('iot-demo');
  });

  it('never loses or terminates an ongoing run when the suite is switched', async () => {
    vi.mocked(labApi.startLabRun).mockResolvedValueOnce({
      run_id: 'run-uuid-1234', accepted: 1, execution_mode: 'telemetry', message: 'Queued.',
    });
    renderComponent();

    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });
    fireEvent.click(screen.getByRole('button', { name: /Social Network CPU Saturation/i }));
    fireEvent.click(screen.getByRole('button', { name: /inject kịch bản này/i }));
    expect(await screen.findByText('running')).toBeInTheDocument();

    const suiteSelect = screen.getByRole('combobox', { name: 'Chọn bộ mô phỏng' });
    fireEvent.change(suiteSelect, { target: { value: 'iot-demo' } });

    expect(screen.getByText('running')).toBeInTheDocument();
    expect(labApi.cancelLabRun).not.toHaveBeenCalled();
  });

  it('filters out fixture scenarios and only displays telemetry scenarios', async () => {
    const rawFixture = {
      ...firstTelemetryScenario,
      scenario_id: 'pure_fixture',
      public_metadata: { ...firstTelemetryScenario.public_metadata, name: 'Offline Fixture Only' },
      execution_mode: 'fixture' as const,
    };
    vi.mocked(labApi.fetchLabScenarios).mockResolvedValueOnce({
      items: [firstTelemetryScenario, rawFixture],
      total: 2,
    });
    renderComponent();
    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });
    expect(screen.queryByText('Offline Fixture Only')).not.toBeInTheDocument();
  });

  it('renders the exact Vietnamese source labels for cloud and IoT scenarios', async () => {
    renderComponent();
    await screen.findByRole('heading', { name: 'Hotel Reservation Misconfiguration' });
    expect(screen.getAllByText('Cloud lab thật').length).toBeGreaterThan(0);

    const suiteSelect = screen.getByRole('combobox', { name: 'Chọn bộ mô phỏng' });
    fireEvent.change(suiteSelect, { target: { value: 'iot-demo' } });
    await screen.findByRole('heading', { name: 'Camera Collector Gap' });
    expect(screen.getAllByText('Thiết bị IoT mô phỏng').length).toBeGreaterThan(0);
  });

  it('restores a tracked run from the `run` URL search parameter on load', async () => {
    renderComponent('/lab?run=run-uuid-1234');

    await waitFor(() => expect(labApi.fetchLabRun).toHaveBeenCalledWith('run-uuid-1234'));
    expect(await screen.findByText('running')).toBeInTheDocument();
    expect(labApi.fetchActiveLabRuns).toHaveBeenCalled();
  });
});
