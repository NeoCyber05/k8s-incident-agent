import { describe, expect, it, vi } from 'vitest';

// jsdom lacks SVGSVGElement.createSVGRect, so Leaflet would detect "no SVG"
// and have no renderer for vector layers. Stub it before Leaflet loads.
vi.hoisted(() => {
  const proto = (globalThis as any).SVGSVGElement?.prototype;
  if (proto && !proto.createSVGRect) {
    proto.createSVGRect = () => ({ x: 0, y: 0, width: 0, height: 0 });
  }
});
import { render } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { FieldMap, type FieldMapProps } from './FieldMap';
import { buildCorridorLines, buildMapModel } from './model';
import { powerOutageIncident, powerOutageState, topologyFixture } from './fixtures';

const model = buildMapModel(topologyFixture, powerOutageState, [powerOutageIncident]);

function renderMap(
  initialZoom: number,
  overrides: Partial<Pick<FieldMapProps, 'corridors' | 'heatPoints' | 'showHeat'>> = {},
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
    expect(sites.map((site) => site.textContent)).toEqual(['Ngã Tư Sở0/3', 'Ngã Tư Vọng0/1']);
    expect(sites[0].getAttribute('data-incident')).toBe('true');
    expect(sites[0].getAttribute('data-health')).toBe('offline');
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
