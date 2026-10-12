import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { LiveMapPage } from './LiveMapPage';
import { NodePopup } from './NodePopup';
import {
  ItsModuleDisabledError,
  fetchItsActiveIncidents,
  fetchItsCorridors,
  fetchItsFieldState,
  fetchItsHeatmap,
  fetchItsNearbyDevices,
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
import type { ItsNearbyResponse } from './types';

vi.mock('./api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./api')>();
  return {
    ...actual,
    fetchItsTopology: vi.fn(),
    fetchItsFieldState: vi.fn(),
    fetchItsActiveIncidents: vi.fn(),
    fetchItsCorridors: vi.fn(),
    fetchItsHeatmap: vi.fn(),
    fetchItsNodeAssessment: vi.fn(),
    fetchItsNearbyDevices: vi.fn(),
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
    vi.mocked(fetchItsFieldState).mockResolvedValue({ ...powerOutageState, observed_at: new Date().toISOString() });
    vi.mocked(fetchItsActiveIncidents).mockResolvedValue({ incidents: [powerOutageIncident] });
    vi.mocked(fetchItsCorridors).mockResolvedValue({ corridors: [] });
    vi.mocked(fetchItsHeatmap).mockResolvedValue({ window_hours: 168, points: [] });
  });

  it('bounds search rows at 50 and reaches tail devices with load more and exact search', async () => {
    const seed = topologyFixture.find(n => n.kind === 'device')!;
    const city = Array.from({ length: 120 }, (_, i) => ({ ...seed, id: `CITY-${i}` }));
    vi.mocked(fetchItsTopology).mockResolvedValue({ nodes: [...topologyFixture.filter(n => n.kind !== 'device'), ...city] });
    renderPage();
    const search = await screen.findByRole('searchbox', { name: 'Tìm thiết bị hoặc nút giao' });
    fireEvent.change(search, { target: { value: 'CITY-' } });
    const results = screen.getByRole('region', { name: 'Kết quả tìm kiếm' });
    expect(results.querySelectorAll('.livemap-result')).toHaveLength(50);
    fireEvent.click(within(results).getByRole('button', { name: /Xem thêm/ }));
    expect(results.querySelectorAll('.livemap-result')).toHaveLength(100);
    fireEvent.change(search, { target: { value: 'CITY-119' } });
    expect(within(results).getByRole('button', { name: /CITY-119/ })).toBeInTheDocument();
  });

  it('derives camera, other-device and simulated-site labels from actual inventory', async () => {
    vi.mocked(fetchItsTopology).mockResolvedValue({ nodes: topologyFixture.map(node => node.kind === 'site' ? { ...node, attributes: { ...node.attributes, telemetry_source: 'simulator' } } : node) });
    renderPage();
    const cameraLabel = await screen.findByText('Camera', { selector: '.livemap-summary dt' });
    expect(cameraLabel.parentElement).toHaveTextContent('3');
    const otherLabel = screen.getByText('Thiết bị khác', { selector: '.livemap-summary dt' });
    expect(otherLabel.parentElement).toHaveTextContent('1');
    expect(screen.getByText(/2 điểm mô phỏng/)).toBeInTheDocument();
  });

  it('counts sites with default simulator source alongside explicit simulated sites', async () => {
    vi.mocked(fetchItsTopology).mockResolvedValue({ nodes: topologyFixture.map(node => node.kind === 'site' ? { ...node, attributes: {} } : node) });
    renderPage();
    expect(await screen.findByText(/2 điểm mô phỏng/)).toBeInTheDocument();
  });

  it('expires health, scores and forecasts after a successful observation followed by a failed poll', async () => {
    const start = Date.now();
    let now = start;
    const clock = vi.spyOn(Date, 'now').mockImplementation(() => now);
    vi.mocked(fetchItsFieldState)
      .mockResolvedValueOnce({ ...forecastState, observed_at: new Date(start).toISOString() })
      .mockRejectedValue(new Error('poll failed'));
    try {
      renderPage();
      expect(await screen.findByText('marker-CAM-03')).toHaveAttribute('data-health', 'degraded');
      fireEvent.click(screen.getByRole('tab', { name: /Dự báo/ }));
      expect(await screen.findByTestId('forecast-row-CB-02-overheat')).toBeInTheDocument();
      fireEvent.click(screen.getByRole('button', { name: /Làm mới/ }));
      expect(await screen.findByText(/Không tải được telemetry/)).toBeInTheDocument();
      now = start + 31_000;
      await act(async () => { await new Promise(resolve => setTimeout(resolve, 1100)); });
      expect(screen.getByText('marker-CAM-03')).toHaveAttribute('data-health', 'unknown');
      expect(screen.queryByTestId('forecast-row-CB-02-overheat')).not.toBeInTheDocument();
      expect(screen.getByText('Thiết bị hoạt động').closest('dl')).toHaveTextContent('0/4');
    } finally {
      clock.mockRestore();
    }
  });

  it('mounts only the first 50 network links and forecasts, then exposes the rest', async () => {
    const uplink = topologyFixture.find(node => node.kind === 'uplink')!;
    const camera = topologyFixture.find(node => node.id === 'CAM-03')!;
    const forecast = forecastState.nodes['CAM-03'].forecasts![0];
    vi.mocked(fetchItsTopology).mockResolvedValue({ nodes: [
      ...topologyFixture,
      ...Array.from({ length: 120 }, (_, i) => ({ ...uplink, id: `LINK-${i}` })),
      ...Array.from({ length: 120 }, (_, i) => ({ ...camera, id: `FORECAST-${i}` })),
    ] });
    vi.mocked(fetchItsFieldState).mockResolvedValue({ observed_at: new Date().toISOString(), available: true, nodes: Object.fromEntries(Array.from({ length: 120 }, (_, i) => [`FORECAST-${i}`, { health: 'degraded', reasons: [], metrics: {}, forecasts: [forecast] }])) });
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Lớp hiển thị' }));
    expect(document.querySelectorAll('.livemap-links li')).toHaveLength(0);
    fireEvent.click(screen.getByText(/Mạng truyền dẫn/));
    expect(document.querySelectorAll('.livemap-links li')).toHaveLength(50);
    fireEvent.click(screen.getByRole('button', { name: /Xem thêm.*mạng/i }));
    expect(document.querySelectorAll('.livemap-links li')).toHaveLength(100);
    fireEvent.click(screen.getByRole('button', { name: 'Đóng lớp hiển thị' }));
    fireEvent.click(screen.getByRole('button', { name: 'Lớp hiển thị' }));
    expect(document.querySelectorAll('.livemap-links li')).toHaveLength(0);
    fireEvent.click(screen.getByRole('button', { name: 'Đóng lớp hiển thị' }));
    fireEvent.click(screen.getByRole('tab', { name: /Dự báo/ }));
    expect(document.querySelectorAll('.livemap-forecasts li')).toHaveLength(50);
    fireEvent.click(screen.getByRole('button', { name: /Xem thêm.*dự báo/i }));
    expect(document.querySelectorAll('.livemap-forecasts li')).toHaveLength(100);
  });

  it('renders live summary, markers and the blast zone', async () => {
    renderPage();
    expect(await screen.findByText('marker-CB-01')).toBeInTheDocument();
    expect(await screen.findByText('zone-CB-01-3')).toBeInTheDocument();
    const summary = screen.getByText('Thiết bị hoạt động').closest('dl')!;
    expect(within(summary).getByText('0/4')).toBeInTheDocument();
    expect(screen.getByText('marker-CAM-01')).toHaveAttribute('data-health', 'offline');
  });

  it('finds a device by ID and its junction without requiring accents', async () => {
    renderPage();
    const search = await screen.findByRole('searchbox', { name: 'Tìm thiết bị hoặc nút giao' });
    fireEvent.change(search, { target: { value: 'cam-03' } });
    const results = screen.getByRole('region', { name: 'Kết quả tìm kiếm' });
    expect(within(results).getByRole('button', { name: /CAM-03/ })).toBeInTheDocument();
    expect(within(results).queryByRole('button', { name: /CAM-01/ })).not.toBeInTheDocument();
    fireEvent.change(search, { target: { value: 'nga tu so' } });
    expect(within(results).getByRole('button', { name: /CAM-01/ })).toBeInTheDocument();
    expect(within(results).queryByRole('button', { name: /CAM-03/ })).not.toBeInTheDocument();
  });

  it('keeps junctions, incidents and forecasts accessible after collapsing the panel', async () => {
    renderPage();
    const collapse = await screen.findByRole('button', { name: 'Thu gọn bảng bản đồ' });
    fireEvent.click(collapse);
    expect(screen.queryByRole('tablist')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Mở bảng bản đồ' }));
    fireEvent.click(screen.getByRole('tab', { name: /Sự cố/ }));
    expect(await screen.findByTestId('its-incident-inc-1')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('tab', { name: /Nút giao/ }));
    fireEvent.change(screen.getByRole('combobox', { name: 'Lọc trạng thái' }), { target: { value: 'offline' } });
    expect(screen.getByRole('button', { name: /Ngã Tư Sở.*thiết bị hoạt động/ })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Ngã Tư Vọng.*thiết bị hoạt động/ })).not.toBeInTheDocument();
  });

  it('clears a blocking health filter when locating a device and closes the phone sheet', async () => {
    vi.stubGlobal('matchMedia', () => ({ matches: true }));
    try {
      renderPage();
      const search = await screen.findByRole('searchbox', { name: 'Tìm thiết bị hoặc nút giao' });
      fireEvent.change(screen.getByRole('combobox', { name: 'Lọc trạng thái' }), { target: { value: 'degraded' } });
      fireEvent.change(search, { target: { value: 'CAM-03' } });
      const results = screen.getByRole('region', { name: 'Kết quả tìm kiếm' });
      fireEvent.click(within(results).getByRole('button', { name: /CAM-03/ }));
      expect(screen.getByRole('button', { name: 'Mở bảng bản đồ' })).toBeInTheDocument();
      fireEvent.click(screen.getByRole('button', { name: 'Mở bảng bản đồ' }));
      expect(screen.getByRole('combobox', { name: 'Lọc trạng thái' })).toHaveValue('all');
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it.each(['site', 'incident'])('reveals target layers and resets health filtering when focusing a %s', async (target) => {
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Lớp hiển thị' }));
    fireEvent.click(screen.getByRole('button', { name: 'Camera' }));
    fireEvent.click(screen.getByRole('button', { name: 'Tủ kỹ thuật' }));
    fireEvent.change(screen.getByRole('combobox', { name: 'Lọc trạng thái' }), { target: { value: 'offline' } });
    if (target === 'site') {
      fireEvent.click(screen.getByRole('button', { name: /Ngã Tư Sở.*thiết bị hoạt động/ }));
    } else {
      fireEvent.click(screen.getByRole('tab', { name: /Sự cố/ }));
      fireEvent.click(within(await screen.findByTestId('its-incident-inc-1')).getByRole('button', { name: 'Định vị' }));
    }
    expect(screen.getByRole('combobox', { name: 'Lọc trạng thái' })).toHaveValue('all');
    expect(screen.getByRole('button', { name: 'Camera' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: 'Tủ kỹ thuật' })).toHaveAttribute('aria-pressed', 'true');
  });

  it('restores keyboard focus after closing transient panels', async () => {
    renderPage();
    const collapse = await screen.findByRole('button', { name: 'Thu gọn bảng bản đồ' });
    collapse.focus();
    fireEvent.click(collapse);
    const open = screen.getByRole('button', { name: 'Mở bảng bản đồ' });
    expect(open).toHaveFocus();
    fireEvent.click(open);
    expect(screen.getByRole('searchbox', { name: 'Tìm thiết bị hoặc nút giao' })).toHaveFocus();
    const layers = screen.getByRole('button', { name: 'Lớp hiển thị' });
    fireEvent.click(layers);
    const close = screen.getByRole('button', { name: 'Đóng lớp hiển thị' });
    close.focus();
    fireEvent.click(close);
    expect(layers).toHaveFocus();
  });

  it('lists the incident with root cause, impact and AI summary', async () => {
    renderPage();
    fireEvent.click(await screen.findByRole('tab', { name: /Sự cố/ }));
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
    fireEvent.click(await screen.findByRole('tab', { name: /Sự cố/ }));
    const card = await screen.findByTestId('its-incident-inc-1');
    expect(within(card).getByText('Cảnh báo sớm')).toBeInTheDocument();
  });

  it('toggles map layers', async () => {
    renderPage();
    await screen.findByText('marker-CAM-01');
    fireEvent.click(screen.getByRole('button', { name: 'Lớp hiển thị' }));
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
    fireEvent.click(await screen.findByRole('tab', { name: /Sự cố/ }));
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
    fireEvent.click(await screen.findByRole('tab', { name: /Dự báo/ }));
    expect(await screen.findByText(/Không thiết bị nào có xu hướng tiến tới ngưỡng lỗi/)).toBeInTheDocument();
  });

  it('shows predicted failures in the forecast panel', async () => {
    vi.mocked(fetchItsFieldState).mockResolvedValue({ ...forecastState, observed_at: new Date().toISOString() });
    renderPage();
    fireEvent.click(await screen.findByRole('tab', { name: /Dự báo/ }));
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
    fireEvent.click(await screen.findByRole('tab', { name: /Sự cố/ }));
    expect(await screen.findByText(/Không có sự cố ITS đang mở/)).toBeInTheDocument();
  });

  it('warns when live telemetry is unavailable', async () => {
    vi.mocked(fetchItsFieldState).mockResolvedValue({ observed_at: '2026-09-28T08:00:00Z', available: false, nodes: {} });
    renderPage();
    expect(await screen.findByText(/Telemetry không còn mới hoặc không khả dụng/)).toBeInTheDocument();
  });

  it('explains how to enable the module when the API is disabled', async () => {
    vi.mocked(fetchItsTopology).mockRejectedValue(new ItsModuleDisabledError());
    renderPage();
    expect(await screen.findByText('Module ITS chưa được bật')).toBeInTheDocument();
    expect(fetchItsFieldState).not.toHaveBeenCalled();
  });
});

const nearbyCam01: ItsNearbyResponse = {
  node_id: 'CAM-01',
  radius_m: 300,
  assets: [
    { id: 'CAM-02', kind: 'device', site_id: 'nga-tu-so', display_name: null, device_type: 'camera', lat: 21.0028, lon: 105.8203, distance_m: 120.2 },
  ],
};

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
    vi.mocked(fetchItsNearbyDevices).mockReset().mockResolvedValue(nearbyCam01);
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

  it('lists nearby devices with distance and live health for a failing device', async () => {
    const healthById = new Map(model.nodes.map((node) => [node.id, node.health] as const));
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <NodePopup node={model.nodes.find((node) => node.id === 'CAM-01')!} incidents={[powerOutageIncident]} healthById={healthById} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const nearby = await screen.findByTestId('nearby-CAM-01');
    expect(fetchItsNearbyDevices).toHaveBeenCalledWith('CAM-01');
    expect(nearby).toHaveTextContent('CAM-02');
    expect(nearby).toHaveTextContent('120 m');
    expect(within(nearby).getByText('Mất kết nối')).toBeInTheDocument();
  });

  it('does not look up nearby devices for infrastructure nodes', () => {
    renderPopup('CB-01');
    expect(screen.queryByLabelText('Thiết bị lân cận')).not.toBeInTheDocument();
    expect(fetchItsNearbyDevices).not.toHaveBeenCalled();
  });
});
