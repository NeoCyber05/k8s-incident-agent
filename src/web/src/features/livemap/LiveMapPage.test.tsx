import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { LiveMapPage } from './LiveMapPage';
import { NodePopup } from './NodePopup';
import {
  ItsModuleDisabledError,
  fetchItsActiveIncidents,
  fetchItsFieldState,
  fetchItsNodeAssessment,
  fetchItsTopology,
} from './api';
import { buildMapModel } from './model';
import {
  cameraHangAssessment,
  forecastState,
  powerOutageAssessment,
  powerOutageIncident,
  powerOutageState,
  topologyFixture,
} from './fixtures';
import type { FieldMapProps } from './FieldMap';

vi.mock('./api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./api')>();
  return {
    ...actual,
    fetchItsTopology: vi.fn(),
    fetchItsFieldState: vi.fn(),
    fetchItsActiveIncidents: vi.fn(),
    fetchItsNodeAssessment: vi.fn(),
  };
});

// Leaflet needs a real layout engine; the page contract is tested through a
// lightweight stand-in that exposes what the map would render.
vi.mock('./FieldMap', () => ({
  FieldMap: ({ model, visibleKinds, onSelectNode }: FieldMapProps) => (
    <div data-testid="field-map">
      {model.nodes
        .filter((node) => visibleKinds.has(node.kind))
        .map((node) => (
          <button key={node.id} type="button" data-health={node.health} onClick={() => onSelectNode(node.id)}>
            marker-{node.id}
          </button>
        ))}
      {model.zones.map((zone) => (
        <span key={zone.incidentId}>zone-{zone.rootIds.join(',')}-{zone.deviceIds.length}</span>
      ))}
    </div>
  ),
}));

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <LiveMapPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('LiveMapPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(fetchItsTopology).mockResolvedValue({ nodes: topologyFixture });
    vi.mocked(fetchItsFieldState).mockResolvedValue(powerOutageState);
    vi.mocked(fetchItsActiveIncidents).mockResolvedValue({ incidents: [powerOutageIncident] });
  });

  it('renders live summary, markers and the blast zone', async () => {
    renderPage();
    expect(await screen.findByText('marker-CB-01')).toBeInTheDocument();
    expect(await screen.findByText('zone-CB-01-3')).toBeInTheDocument();
    const summary = screen.getByText('Thiết bị hoạt động').closest('dl')!;
    expect(within(summary).getByText('0/4')).toBeInTheDocument();
    expect(screen.getByText('marker-CAM-01')).toHaveAttribute('data-health', 'offline');
  });

  it('describes the page in terms of generic devices', async () => {
    renderPage();
    expect(await screen.findByText(/thiết bị tại các nút giao/)).toBeInTheDocument();
    expect(screen.queryByText(/camera và cảm biến/)).not.toBeInTheDocument();
  });

  it('lists the incident with root cause, impact and AI summary', async () => {
    renderPage();
    const card = await screen.findByTestId('its-incident-inc-1');
    expect(within(card).getByText('ITSCabinetPowerFailure · CB-01')).toBeInTheDocument();
    expect(within(card).getByText('3 thiết bị · 3 cảnh báo gộp')).toBeInTheDocument();
    expect(within(card).getByText(/Tủ CB-01 mất nguồn lưới, UPS cạn/)).toBeInTheDocument();
    expect(within(card).getByRole('link', { name: /Chi tiết/ })).toHaveAttribute('href', '/incidents/inc-1');
  });

  it('shows a predictive badge for incidents raised from an early-warning alert', async () => {
    vi.mocked(fetchItsActiveIncidents).mockResolvedValue({
      incidents: [{ ...powerOutageIncident, predictive: true }],
    });
    renderPage();
    const card = await screen.findByTestId('its-incident-inc-1');
    expect(within(card).getByText('Cảnh báo sớm')).toBeInTheDocument();
  });

  it('toggles map layers', async () => {
    renderPage();
    await screen.findByText('marker-CAM-01');
    fireEvent.click(screen.getByRole('button', { name: 'Camera' }));
    expect(screen.queryByText('marker-CAM-01')).not.toBeInTheDocument();
    expect(screen.getByText('marker-IOT-01')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Camera' })).toHaveAttribute('aria-pressed', 'false');
  });

  it('shows a recovered incident as healed without counting it as open', async () => {
    vi.mocked(fetchItsActiveIncidents).mockResolvedValue({
      incidents: [{ ...powerOutageIncident, status: 'RECOVERY_PENDING', close_after: '2026-09-28T08:10:00Z' }],
    });
    renderPage();
    const card = await screen.findByTestId('its-incident-inc-1');
    expect(within(card).getByText('Đã phục hồi')).toBeInTheDocument();
    expect(within(card).getByText(/Mọi cảnh báo đã hết/)).toBeInTheDocument();
    expect(within(card).getByRole('button', { name: /Xem nút giao/ })).toBeInTheDocument();
    expect(within(card).queryByRole('button', { name: /Định vị/ })).not.toBeInTheDocument();
    expect(screen.queryByText('zone-CB-01-3')).not.toBeInTheDocument();
    const summary = screen.getByText('Sự cố đang mở').closest('div')!;
    expect(within(summary).getByText('0')).toBeInTheDocument();
  });

  it('lists forecasts soonest first and says when there are none', async () => {
    renderPage();
    expect(await screen.findByText(/Không thiết bị nào có xu hướng tiến tới ngưỡng lỗi/)).toBeInTheDocument();
  });

  it('shows predicted failures in the forecast panel', async () => {
    vi.mocked(fetchItsFieldState).mockResolvedValue(forecastState);
    renderPage();
    const panel = await screen.findByRole('region', { name: 'Dự báo sự cố' });
    const rows = await within(panel).findAllByRole('button');
    expect(rows.map((row) => row.getAttribute('data-testid'))).toEqual([
      'forecast-row-CB-02-overheat',
      'forecast-row-CAM-03-lens_degradation',
    ]);
    expect(within(rows[0]).getByText('~3 phút')).toBeInTheDocument();
    expect(within(rows[0]).getByText(/Quá nhiệt/)).toBeInTheDocument();
  });

  it('shows a calm empty state when there are no incidents', async () => {
    vi.mocked(fetchItsActiveIncidents).mockResolvedValue({ incidents: [] });
    renderPage();
    expect(await screen.findByText(/Không có sự cố ITS đang mở/)).toBeInTheDocument();
  });

  it('warns when live telemetry is unavailable', async () => {
    vi.mocked(fetchItsFieldState).mockResolvedValue({ observed_at: '2026-09-28T08:00:00Z', available: false, nodes: {} });
    renderPage();
    expect(await screen.findByText(/Không truy vấn được telemetry trực tiếp/)).toBeInTheDocument();
  });

  it('explains how to enable the module when the API is disabled', async () => {
    vi.mocked(fetchItsTopology).mockRejectedValue(new ItsModuleDisabledError());
    renderPage();
    expect(await screen.findByText('Module ITS chưa được bật')).toBeInTheDocument();
    expect(fetchItsFieldState).not.toHaveBeenCalled();
  });
});

describe('NodePopup', () => {
  const model = buildMapModel(topologyFixture, powerOutageState, [powerOutageIncident]);
  const renderPopup = (id: string, incidents = [powerOutageIncident]) =>
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <NodePopup node={model.nodes.find((node) => node.id === id)!} incidents={incidents} />
        </MemoryRouter>
      </QueryClientProvider>,
    );

  beforeEach(() => {
    vi.mocked(fetchItsNodeAssessment).mockReset().mockResolvedValue(powerOutageAssessment);
  });

  it("shows the agent's Patient-0 verdict for a symptom device", async () => {
    renderPopup('CAM-01');
    const assessment = await screen.findByTestId('assessment-CAM-01');
    expect(fetchItsNodeAssessment).toHaveBeenCalledWith('CAM-01');
    expect(assessment).toHaveTextContent('CB-01 · mains lost, UPS exhausted — CAM-01 chỉ là triệu chứng');
    expect(assessment).toHaveTextContent('3 thiết bị');
    expect(assessment).toHaveTextContent('Phiếu sửa chữa cho CB-01 (power)');
  });

  it('offers a PoE reset when the agent blames the device itself', async () => {
    vi.mocked(fetchItsNodeAssessment).mockResolvedValue(cameraHangAssessment);
    renderPopup('CAM-01');
    const assessment = await screen.findByTestId('assessment-CAM-01');
    expect(assessment).toHaveTextContent('(chính thiết bị này)');
    expect(assessment).toHaveTextContent('SW-01, CB-01, FIBER-NTS-01');
    expect(assessment).toHaveTextContent('Reset PoE cổng 1 · SW-01 cho CAM-01 (cần phê duyệt)');
  });

  it('does not ask the agent about healthy nodes', () => {
    const healthy = { ...model.nodes.find((node) => node.id === 'CAM-03')!, health: 'online' as const };
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <NodePopup node={healthy} incidents={[]} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(screen.queryByLabelText('Agent đánh giá')).not.toBeInTheDocument();
    expect(fetchItsNodeAssessment).not.toHaveBeenCalled();
  });

  it('shows root-cause context, causal chain and incident link for the root cabinet', () => {
    renderPopup('CB-01');
    expect(screen.getByText('Nguyên nhân gốc của sự cố')).toBeInTheDocument();
    expect(screen.getByText('Mất nguồn lưới tủ CB-01')).toBeInTheDocument();
    expect(screen.getByText('UPS cạn, switch PoE mất điện')).toBeInTheDocument();
    expect(screen.getByText('Mất nguồn')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Mở sự cố/ })).toHaveAttribute('href', '/incidents/inc-1');
  });

  it('shows camera telemetry and no incident section for a healthy-site camera', () => {
    renderPopup('CAM-03');
    expect(screen.getByText('Bitrate còn 50% so với chuẩn')).toBeInTheDocument();
    expect(screen.getByText('24,1')).toBeInTheDocument();
    expect(screen.queryByText(/Nằm trong vùng ảnh hưởng/)).not.toBeInTheDocument();
  });

  it('shows the health score breakdown and forecast for a heating cabinet', () => {
    const forecastModel = buildMapModel(topologyFixture, forecastState, []);
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <NodePopup node={forecastModel.nodes.find((node) => node.id === 'CB-02')!} incidents={[]} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const score = screen.getByRole('region', { name: 'Điểm sức khỏe' });
    expect(within(score).getByText('66')).toBeInTheDocument();
    expect(within(score).getByText('Trung bình')).toBeInTheDocument();
    expect(within(score).getByText('Quạt ngừng quay')).toBeInTheDocument();
    expect(screen.getByTestId('forecast-CB-02-overheat')).toHaveTextContent('Dự báo quá nhiệt 65°C sau ~3 phút');
  });

  it('hides the score when there is no telemetry', () => {
    renderPopup('CAM-01');
    expect(screen.queryByRole('region', { name: 'Điểm sức khỏe' })).not.toBeInTheDocument();
  });

  it('shows a pending message while the RCA is still running', () => {
    const pending = {
      ...powerOutageIncident,
      root_alerts: [{ ...powerOutageIncident.root_alerts[0], analysis: { ...powerOutageIncident.root_alerts[0].analysis!, state: 'ANALYZING', summary: null } }],
    };
    renderPopup('CAM-01', [pending]);
    expect(screen.getByText('Nằm trong vùng ảnh hưởng')).toBeInTheDocument();
    expect(screen.getByText(/AI đang thu thập bằng chứng/)).toBeInTheDocument();
  });
});
