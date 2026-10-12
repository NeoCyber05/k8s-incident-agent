import { describe, expect, it, vi } from 'vitest';

// jsdom lacks SVGSVGElement.createSVGRect, so Leaflet would detect "no SVG"
// and have no renderer for vector layers. Stub it before Leaflet loads.
vi.hoisted(() => {
  const proto = (globalThis as any).SVGSVGElement?.prototype;
  if (proto && !proto.createSVGRect) {
    proto.createSVGRect = () => ({ x: 0, y: 0, width: 0, height: 0 });
  }
});
import L from 'leaflet';
// jsdom supplies a canvas element but no drawing context; retain SVG assertions.
Object.defineProperty(L.Browser, 'canvas', { value: false, configurable: true });
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { FieldMap, type FieldMapProps } from './FieldMap';
import { buildCorridorLines, buildMapModel } from './model';
import { powerOutageIncident, powerOutageState, topologyFixture } from './fixtures';

const model = buildMapModel(topologyFixture, powerOutageState, [powerOutageIncident]);

function renderMap(
  initialZoom: number,
  overrides: Partial<FieldMapProps> = {},
) {
  return render(
    <MemoryRouter>
      <div style={{ width: 800, height: 600 }}>
        <FieldMap
          model={model}
          incidents={[powerOutageIncident]}
          visibleKinds={new Set(['cabinet', 'camera', 'sensor'])}
          selectedNodeId="CAM-03"
          focus={null}
          onSelectNode={() => undefined}
          onSelectSite={() => undefined}
          initialZoom={initialZoom}
          {...overrides}
        />
      </div>
    </MemoryRouter>,
  );
}

describe('FieldMap (Leaflet in jsdom)', () => {
  it('renders device markers with status, role and label, plus the blast zone label at detail zoom', () => {
    const { container } = renderMap(17);
    const markers = container.querySelectorAll('.livemap-marker');
    expect(markers).toHaveLength(6);
    const root = container.querySelector('.livemap-marker[data-role="root"]');
    expect(root?.getAttribute('data-kind')).toBe('cabinet');
    expect(root?.textContent).toContain('CB-01');
    expect(root?.querySelector('svg')).not.toBeNull();
    expect(container.querySelector('.livemap-marker[data-selected="true"]')?.textContent).toContain('CAM-03');
    expect(container.textContent).toContain('Vùng ảnh hưởng · CB-01');
    expect(container.textContent).toContain('3 thiết bị');
    expect(container.querySelector('.livemap-site')).toBeNull();
    // Cabinet power loss takes the whole group down: solid red ring, not dashed.
    const zone = container.querySelector('path.livemap-zone-outage');
    expect(zone?.getAttribute('stroke')).toBe('#e5484d');
    expect(zone?.getAttribute('stroke-dasharray')).toBeNull();
  });

  it('collapses devices into one marker per intersection at overview zoom', () => {
    const { container } = renderMap(14);
    expect(container.querySelectorAll('.livemap-marker')).toHaveLength(0);
    const sites = Array.from(container.querySelectorAll('.livemap-site'));
    expect(sites.map((site) => site.querySelector('.livemap-site-count')?.textContent)).toEqual(['3', '1']);
    expect(sites[0].getAttribute('data-incident')).toBe('true');
    expect(sites[0].getAttribute('data-health')).toBe('offline');
  });

  it('updates the site hover summary when fresh telemetry arrives', () => {
    const unknown = buildMapModel(topologyFixture, { ...powerOutageState, available: false }, []);
    const recovering = renderMap(14, { model: unknown });
    const healthy = buildMapModel(topologyFixture, {
      ...powerOutageState,
      nodes: Object.fromEntries(topologyFixture.map((node) => [node.id, { health: 'online', reasons: [], metrics: {} }])),
    }, []);
    recovering.rerender(<MemoryRouter><div style={{ width: 800, height: 600 }}><FieldMap model={healthy} incidents={[]} visibleKinds={new Set(['cabinet', 'camera', 'sensor'])} selectedNodeId={null} focus={null} onSelectNode={() => undefined} onSelectSite={() => undefined} initialZoom={14} /></div></MemoryRouter>);
    const site = recovering.container.querySelector('.livemap-site[data-health="online"]');
    expect(site).toHaveAttribute('title', expect.stringContaining('3/3 thiết bị hoạt động'));
    expect(site?.closest('.leaflet-marker-icon')).not.toHaveAttribute('title');
  });

  it('marks faults at both zoom levels and clears the warning when nodes recover', () => {
    const { container, unmount } = renderMap(17);
    expect(container.querySelector('.livemap-marker[data-role="root"]')).toHaveAttribute('data-alert', 'danger');
    expect(container.querySelector('.livemap-marker[data-health="degraded"]')).toHaveAttribute('data-alert', 'warning');
    expect(container.querySelector('.livemap-marker[data-health="online"] .livemap-marker-alert')).toBeNull();
    unmount();
    const overview = renderMap(14);
    expect(overview.container.querySelector('.livemap-site[data-health="offline"] .livemap-marker-alert')).not.toBeNull();
    overview.unmount();
    const recovered = buildMapModel(topologyFixture, {
      ...powerOutageState,
      nodes: Object.fromEntries(topologyFixture.map((node) => [node.id, { health: 'online', reasons: [], metrics: {} }])),
    }, [{ ...powerOutageIncident, status: 'RECOVERY_PENDING' }]);
    const healthy = renderMap(17, { model: recovered });
    expect(healthy.container.querySelectorAll('[data-alert="danger"], [data-alert="warning"]')).toHaveLength(0);
    expect(healthy.container.querySelector('.livemap-marker-alert')).toBeNull();
  });

  it('preserves unknown as unconfirmed instead of displaying a fault', () => {
    const unknown = buildMapModel(topologyFixture, { ...powerOutageState, available: false }, []);
    const { container } = renderMap(14, { model: unknown, incidents: [] });
    expect(container.querySelectorAll('.livemap-site[data-health="unknown"]')).toHaveLength(2);
    expect(container.querySelector('.livemap-marker-alert')).toBeNull();
  });

  it.each(['online', 'unknown'] as const)('does not flash %s telemetry because the incident poll still reports OPEN', (health) => {
    const current = buildMapModel(topologyFixture, {
      ...powerOutageState,
      available: health !== 'unknown',
      nodes: Object.fromEntries(topologyFixture.map((node) => [node.id, { health, reasons: [], metrics: {} }])),
    }, [powerOutageIncident]);
    const overview = renderMap(14, { model: current });
    expect(overview.container.querySelector('.livemap-site[data-incident="true"]')).not.toBeNull();
    expect(overview.container.querySelector('.livemap-marker-alert')).toBeNull();
    overview.unmount();
    const detail = renderMap(17, { model: current });
    expect(detail.container.querySelector('.livemap-marker[data-role="root"]')).not.toBeNull();
    expect(detail.container.querySelector('.livemap-marker-alert')).toBeNull();
  });

  it('draws corridors at overview zoom and the heat layer when enabled', () => {
    const { container } = renderMap(14, {
      corridors: buildCorridorLines([{ id: 'c1', name: 'Test', sites: ['nga-tu-so', 'nga-tu-vong'] }], model.sites),
      heatPoints: [{ node_id: 'CAM-01', lat: 21.003, lon: 105.82, count: 4, weight: 1 }],
      showHeat: true,
    });
    expect(container.querySelectorAll('path.livemap-corridor')).toHaveLength(1);
    expect(container.querySelectorAll('path.livemap-heat')).toHaveLength(1);
  });
});

it('tracks real Leaflet bounds on pan and retains selected device beyond the viewport', () => {
  const seed = model.nodes.find(n => n.kind === 'camera')!;
  const cityNodes = Array.from({ length: 7000 }, (_, i) => ({ ...seed, id: `CITY-${i}`, geo: { lat: i < 3500 ? 21 : 22, lon: 105 + (i % 10) * .00001 } }));
  const cityModel = { ...model, nodes: cityNodes, edges: [], zones: [], bounds: null };
  let map: L.Map | undefined;
  const original = L.Map.prototype.getBounds;
  const size = vi.spyOn(L.Map.prototype, 'getSize').mockImplementation(() => L.point(800, 600));
  const bounds = vi.spyOn(L.Map.prototype, 'getBounds').mockImplementation(function(this: L.Map) { map = this; return original.call(this); });
  try {
    const view = renderMap(17, { model: cityModel, selectedNodeId: 'CITY-6999' });
    act(() => { map!.setView([21, 105], 17, { animate: false }); });
    expect(map!.getBounds().contains([22, 105])).toBe(false);
    expect(view.container.querySelectorAll('.livemap-cluster')).toHaveLength(1);
    expect(view.container.querySelector('.livemap-cluster')).toHaveTextContent('3500');
    expect(view.container.querySelector('.livemap-marker[data-selected="true"]')).toHaveTextContent('CITY-6999');
    act(() => { map!.setView([22, 105], 17, { animate: false }); });
    expect(view.container.querySelector('.livemap-cluster')).toHaveTextContent('3499');
    view.unmount();
  } finally { bounds.mockRestore(); size.mockRestore(); }
});

it('focuses a selected tail device from overview and opens its popup', async () => {
  const seed = model.nodes.find(n => n.kind === 'camera')!;
  const cityNodes = Array.from({ length: 7000 }, (_, i) => ({ ...seed, id: `CITY-${i}`, health: 'online' as const, incident: null, geo: { lat: 21 + i * .00001, lon: 105 } }));
  const cityModel = { ...model, nodes: cityNodes, edges: [], zones: [], bounds: null };
  const size = vi.spyOn(L.Map.prototype, 'getSize').mockImplementation(() => L.point(800, 600));
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  try {
    const view = render(<QueryClientProvider client={client}><MemoryRouter><FieldMap model={cityModel} incidents={[]} visibleKinds={new Set(['camera'])} selectedNodeId="CITY-6999" focus={{ type: 'node', id: 'CITY-6999', nonce: 1, instant: true }} onSelectNode={() => undefined} onSelectSite={() => undefined} /></MemoryRouter></QueryClientProvider>);
    await waitFor(() => expect(view.container.querySelector('.leaflet-popup')).toHaveTextContent('CITY-6999'));
    expect(view.container.querySelector('.livemap-marker[data-selected="true"]')).toHaveTextContent('CITY-6999');
    view.unmount();
  } finally { size.mockRestore(); client.clear(); }
});

it('exposes every max-zoom cluster member for selection without searching an ID', () => {
  const seed = model.nodes.find(n => n.kind === 'camera')!;
  const nodes = Array.from({ length: 220 }, (_, i) => ({ ...seed, id: `DENSE-${i}`, geo: seed.geo }));
  const select = vi.fn();
  const view = renderMap(19, { model: { ...model, nodes, edges: [], zones: [], bounds: null }, selectedNodeId: null, onSelectNode: select });
  fireEvent.click(view.container.querySelector('.livemap-cluster')!);
  const list = screen.getByRole('region', { name: 'Thành viên nhóm' });
  expect(within(list).getAllByRole('button', { name: /DENSE-/ })).toHaveLength(50);
  for (let i = 0; i < 4; i++) fireEvent.click(within(list).getByRole('button', { name: /Xem thêm/ }));
  fireEvent.click(within(list).getByRole('button', { name: /DENSE-219/ }));
  expect(select).toHaveBeenCalledWith('DENSE-219');
});

it('opens complete clustered-site membership and selects a site from overview', () => {
  const seed = model.sites[0];
  const sites = Array.from({ length: 220 }, (_, i) => ({ ...seed, id: `SITE-${i}`, name: `City site ${i}` }));
  const nodes = sites.map(site => ({ ...model.nodes[0], id: `NODE-${site.id}`, site: site.id, geo: site.geo }));
  const select = vi.fn();
  const view = renderMap(14, { model: { ...model, sites, nodes, zones: [], edges: [], bounds: null }, onSelectSite: select });
  expect(view.container.querySelectorAll('.livemap-site')).toHaveLength(0);
  fireEvent.click(view.container.querySelector('.livemap-site-cluster')!);
  const list = screen.getByRole('region', { name: 'Nút giao trong nhóm' });
  for (let i = 0; i < 4; i++) fireEvent.click(within(list).getByRole('button', { name: /Xem thêm/ }));
  fireEvent.click(within(list).getByRole('button', { name: /City site 219/ }));
  expect(select).toHaveBeenCalledWith('SITE-219');
});
