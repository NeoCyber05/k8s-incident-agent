import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import L from 'leaflet';
import { Circle, MapContainer, Marker, Polyline, Popup, TileLayer, Tooltip, useMap, useMapEvents } from 'react-leaflet';
import 'leaflet/dist/leaflet.css';
import type { BlastZone, CorridorLine, MapEdge, MapModel, MapNode, MapNodeKind, SiteSummary } from './model';
import type { ItsHeatPoint, ItsIncident, ItsNodeKind } from './types';
import { NodePopup } from './NodePopup';
import { BASEMAP } from './basemap';
import { iconForKind } from './catalog';

/** A request to move the viewport; `instant` skips the fly animation (deep links on load). */
export type MapFocus =
  | ({ nonce: number; instant?: boolean } & (
      | { type: 'node'; id: string }
      | { type: 'zone'; incidentId: string }
      | { type: 'site'; id: string }
    ))
  | null;

/** Below this zoom devices ~40 m apart overlap, so the map shows one marker per intersection. */
export const DETAIL_ZOOM = 16;

export interface FieldMapProps {
  model: MapModel;
  incidents: ItsIncident[];
  visibleKinds: Set<MapNodeKind>;
  selectedNodeId: string | null;
  focus: MapFocus;
  onSelectNode: (id: string) => void;
  onSelectSite: (id: string) => void;
  initialZoom?: number;
  corridors?: CorridorLine[];
  heatPoints?: ItsHeatPoint[];
  showHeat?: boolean;
}

// Keeps node markers and their labels clear of the map edge, zoom control and legend.
const FIT_OPTIONS: L.FitBoundsOptions = { paddingTopLeft: [80, 72], paddingBottomRight: [80, 96], maxZoom: 16 };

const HEALTH_COLOR: Record<string, string> = {
  online: '#5fae8a',
  degraded: '#d6a24a',
  critical: '#e0705f',
  offline: '#d9606e',
  unknown: '#6b7785',
};

const iconCache = new Map<string, L.DivIcon>();

// react-leaflet binds a <Popup> in its own effect, after the marker ref is set,
// so opening must wait until the marker is on the map with its popup bound.
function openWhenReady(marker: L.Marker, attempts = 20): void {
  const onMap = Boolean((marker as unknown as { _map?: L.Map })._map);
  if (onMap && marker.getPopup()) {
    marker.openPopup();
    return;
  }
  if (attempts > 0) setTimeout(() => openWhenReady(marker, attempts - 1), 50);
}

const METERS_PER_DEGREE_LAT = 111_320;

function zoneLabelIcon(zone: BlastZone): L.DivIcon {
  const html =
    `<div class="livemap-zone-label" data-tone="${zone.tone}">` +
    `<span>Vùng ảnh hưởng · ${escapeHtml(zone.rootIds.join(', '))}</span>` +
    `<strong>${zone.deviceIds.length} thiết bị</strong>` +
    `</div>`;
  return L.divIcon({ className: 'livemap-zone-label-wrapper', html, iconSize: [0, 0], iconAnchor: [0, 0] });
}

function escapeHtml(value: string): string {
  return value.replace(/[&<>"']/g, (char) => `&#${char.charCodeAt(0)};`);
}

function siteIcon(site: SiteSummary): L.DivIcon {
  const key = `site|${site.id}|${site.health}|${site.devicesOnline}/${site.devicesTotal}|${site.incidentId ?? ''}`;
  const cached = iconCache.get(key);
  if (cached) return cached;
  const html =
    `<div class="livemap-site" data-health="${site.health}" data-incident="${site.incidentId ? 'true' : 'false'}">` +
    `<span class="livemap-site-dot"></span>` +
    `<span class="livemap-site-name">${escapeHtml(site.name)}</span>` +
    `<span class="livemap-site-count">${site.devicesOnline}/${site.devicesTotal}</span>` +
    `</div>`;
  const icon = L.divIcon({ className: 'livemap-site-wrapper', html, iconSize: [0, 0], iconAnchor: [0, 0] });
  iconCache.set(key, icon);
  return icon;
}

function markerIcon(node: MapNode, selected: boolean): L.DivIcon {
  const role = node.incident?.role ?? 'none';
  const forecast = node.forecasts.length > 0;
  const key = `${node.kind}|${node.typeInfo?.icon ?? ''}|${node.health}|${role}|${selected}|${forecast}|${node.id}`;
  const cached = iconCache.get(key);
  if (cached) return cached;
  const Glyph = iconForKind(node.kind, node.typeInfo?.icon);
  const size = node.kind === 'cabinet' ? 30 : 26;
  const glyph = renderToStaticMarkup(<Glyph size={node.kind === 'cabinet' ? 15 : 13} strokeWidth={2} />);
  const html =
    `<div class="livemap-marker" data-kind="${node.kind}" data-health="${node.health}" ` +
    `data-role="${role}" data-selected="${selected}" data-forecast="${forecast}">` +
    `<span class="livemap-marker-halo"></span>` +
    (forecast ? `<span class="livemap-marker-forecast" title="Có dự báo sự cố"></span>` : '') +
    `<span class="livemap-marker-body">${glyph}</span>` +
    `<span class="livemap-marker-label">${node.id}</span>` +
    `</div>`;
  const icon = L.divIcon({
    className: 'livemap-marker-wrapper',
    html,
    iconSize: [size, size],
    iconAnchor: [size / 2, size / 2],
    popupAnchor: [0, -size / 2 - 4],
  });
  iconCache.set(key, icon);
  return icon;
}

function ViewportController({
  model,
  focus,
  openNodePopup,
}: {
  model: MapModel;
  focus: MapFocus;
  openNodePopup: (id: string) => void;
}) {
  const map = useMap();
  const ready = useRef(false);
  const appliedNonce = useRef<number | null>(null);
  // Fit-all on resize stays on until the operator or a focus request moves the view.
  const autoFit = useRef(true);
  const modelRef = useRef(model);
  const focusRef = useRef(focus);
  modelRef.current = model;
  focusRef.current = focus;

  // Returns true when a pending focus request was applied.
  const applyFocus = (animate: boolean): boolean => {
    const request = focusRef.current;
    if (!request || appliedNonce.current === request.nonce) return false;
    const current = modelRef.current;
    const options = { animate: animate && !request.instant, duration: 0.6 };
    if (request.type === 'node') {
      const node = current.nodes.find((item) => item.id === request.id);
      if (!node) return false;
      map.once('moveend', () => openNodePopup(node.id));
      map.flyTo([node.geo.lat, node.geo.lon], Math.max(map.getZoom(), 18), options);
    } else if (request.type === 'site') {
      const site = current.sites.find((item) => item.id === request.id);
      if (!site) return false;
      map.flyToBounds(site.bounds, { ...options, padding: [80, 80], maxZoom: 18 });
    } else {
      const zone = current.zones.find((item) => item.incidentId === request.incidentId);
      if (!zone) return false;
      const bounds = L.latLng(zone.center.lat, zone.center.lon).toBounds(zone.radiusMeters * 2.4);
      map.flyToBounds(bounds, { ...options, maxZoom: 18 });
    }
    appliedNonce.current = request.nonce;
    autoFit.current = false;
    return true;
  };

  // The container can mount at 0x0, and keeps resizing while the grid layout
  // settles (side panel, scrollbar). Re-measure on every resize; apply a
  // deep-link focus once sized, else keep fitting every node until the view is
  // taken over, otherwise a later shrink crops the outermost nodes.
  useEffect(() => {
    const container = map.getContainer();
    const stopAutoFit = () => {
      autoFit.current = false;
    };
    const sync = () => {
      map.invalidateSize();
      const size = map.getSize();
      if (size.x === 0 || size.y === 0) return;
      if (!ready.current) {
        ready.current = true;
        applyFocus(false);
      }
      if (autoFit.current && modelRef.current.bounds) {
        map.fitBounds(modelRef.current.bounds, { ...FIT_OPTIONS, animate: false });
      }
    };
    sync();
    // Pointer, wheel and keyboard input means the operator took control of the view.
    const userEvents = ['pointerdown', 'wheel', 'keydown'] as const;
    userEvents.forEach((type) => container.addEventListener(type, stopAutoFit, { passive: true }));
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(sync);
    observer?.observe(container);
    return () => {
      observer?.disconnect();
      userEvents.forEach((type) => container.removeEventListener(type, stopAutoFit));
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [map]);

  useEffect(() => {
    if (ready.current) applyFocus(true);
    // Only react to explicit focus requests, not to every model refresh.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focus?.nonce]);

  return null;
}

function ZoomTracker({ onZoom }: { onZoom: (zoom: number) => void }) {
  // setView without animation may finish before this listener is attached,
  // so also resync on moveend/viewreset and once on mount.
  const sync = () => onZoom(map.getZoom());
  const map = useMapEvents({ zoomend: sync, moveend: sync, viewreset: sync });
  useEffect(() => onZoom(map.getZoom()), [map, onZoom]);
  return null;
}

const INFRA_ROOT_KINDS = new Set<ItsNodeKind>(['cabinet', 'switch', 'uplink']);
const OUTAGE_ZONE_COLOR = '#e5484d';

function ZoneLayer({ zone, showLabel }: { zone: BlastZone; showLabel: boolean }) {
  const color = zone.tone === 'danger' ? HEALTH_COLOR.offline : HEALTH_COLOR.degraded;
  // Power, switch and fibre outages drop every device behind them: draw that
  // blast radius as a solid red ring, single-device faults stay dashed.
  const outage = zone.tone === 'danger' && zone.rootKind !== null && INFRA_ROOT_KINDS.has(zone.rootKind);
  // The label sits on the circle's northern edge so it never covers devices.
  const labelLat = zone.center.lat + zone.radiusMeters / METERS_PER_DEGREE_LAT;
  const icon = useMemo(() => zoneLabelIcon(zone), [zone]);
  return (
    <>
      <Circle
        center={[zone.center.lat, zone.center.lon]}
        radius={zone.radiusMeters}
        pathOptions={
          outage
            ? { color: OUTAGE_ZONE_COLOR, weight: 2.5, fillColor: OUTAGE_ZONE_COLOR, fillOpacity: 0.16 }
            : { color, weight: 1.5, dashArray: '6 6', fillColor: color, fillOpacity: 0.1 }
        }
        className={outage ? 'livemap-zone livemap-zone-outage' : 'livemap-zone'}
        interactive={false}
      />
      {showLabel ? (
        <Marker position={[labelLat, zone.center.lon]} icon={icon} interactive={false} keyboard={false} zIndexOffset={1000} />
      ) : null}
    </>
  );
}

function EdgeLayer({ edge }: { edge: MapEdge }) {
  const color = HEALTH_COLOR[edge.health] ?? HEALTH_COLOR.unknown;
  const broken = edge.health === 'offline' || edge.health === 'critical';
  return (
    <Polyline
      positions={[
        [edge.from.lat, edge.from.lon],
        [edge.to.lat, edge.to.lon],
      ]}
      pathOptions={{ color, weight: edge.impacted ? 2 : 1.25, opacity: 0.75, dashArray: broken ? '4 5' : undefined }}
      interactive={false}
    />
  );
}

function CorridorLayer({ line }: { line: CorridorLine }) {
  const color = HEALTH_COLOR[line.health] ?? HEALTH_COLOR.unknown;
  return (
    <Polyline
      positions={line.path.map((point) => [point.lat, point.lon] as [number, number])}
      pathOptions={{ color, weight: 5, opacity: 0.55, lineCap: 'round' }}
      className="livemap-corridor"
    >
      <Tooltip sticky>{line.name}</Tooltip>
    </Polyline>
  );
}

function HeatLayer({ points }: { points: ItsHeatPoint[] }) {
  return (
    <>
      {points.map((point) => (
        <Circle
          key={`heat-${point.node_id}`}
          center={[point.lat, point.lon]}
          radius={60 + 140 * point.weight}
          pathOptions={{
            stroke: false,
            fillColor: point.weight > 0.66 ? '#e5484d' : point.weight > 0.33 ? '#f08c3a' : '#f5c84b',
            fillOpacity: 0.18 + 0.32 * point.weight,
          }}
          className="livemap-heat"
          interactive={false}
        />
      ))}
    </>
  );
}

export function FieldMap({
  model,
  incidents,
  visibleKinds,
  selectedNodeId,
  focus,
  onSelectNode,
  onSelectSite,
  initialZoom = 14,
  corridors = [],
  heatPoints = [],
  showHeat = false,
}: FieldMapProps) {
  const [zoom, setZoom] = useState(initialZoom);
  const detail = zoom >= DETAIL_ZOOM;
  const markerRefs = useRef(new Map<string, L.Marker>());
  const pendingPopup = useRef<string | null>(null);
  // Markers only exist at detail zoom, so a popup requested while flying in
  // from the overview opens as soon as its marker mounts.
  const openNodePopup = useCallback((id: string) => {
    const marker = markerRefs.current.get(id);
    if (marker) {
      openWhenReady(marker);
      pendingPopup.current = null;
    } else {
      pendingPopup.current = id;
    }
  }, []);
  const bindMarker = (id: string) => (marker: L.Marker | null) => {
    if (!marker) {
      markerRefs.current.delete(id);
      return;
    }
    markerRefs.current.set(id, marker);
    if (pendingPopup.current === id) {
      pendingPopup.current = null;
      openWhenReady(marker);
    }
  };
  const visibleNodes = useMemo(
    () => model.nodes.filter((node) => visibleKinds.has(node.kind)),
    [model.nodes, visibleKinds],
  );
  const visibleIds = useMemo(() => new Set(visibleNodes.map((node) => node.id)), [visibleNodes]);
  const center: [number, number] = model.bounds
    ? [(model.bounds[0][0] + model.bounds[1][0]) / 2, (model.bounds[0][1] + model.bounds[1][1]) / 2]
    : [21.0028, 105.8305];

  return (
    <MapContainer
      center={center}
      zoom={initialZoom}
      minZoom={11}
      maxZoom={19}
      className="livemap-canvas"
      zoomControl
      attributionControl
      preferCanvas={false}
    >
      <TileLayer url={BASEMAP.url} attribution={BASEMAP.attribution} maxNativeZoom={BASEMAP.maxNativeZoom} maxZoom={19} />
      {BASEMAP.labelsUrl ? (
        <TileLayer url={BASEMAP.labelsUrl} maxNativeZoom={BASEMAP.maxNativeZoom} maxZoom={19} opacity={0.75} />
      ) : null}
      <ZoomTracker onZoom={setZoom} />
      <ViewportController model={model} focus={focus} openNodePopup={openNodePopup} />
      {!detail && corridors.map((line) => <CorridorLayer key={line.id} line={line} />)}
      {showHeat ? <HeatLayer points={heatPoints} /> : null}
      {model.zones.map((zone) => (
        <ZoneLayer key={zone.incidentId} zone={zone} showLabel={detail} />
      ))}
      {!detail
        ? model.sites.map((site) => (
            <Marker
              key={`site-${site.id}`}
              position={[site.geo.lat, site.geo.lon]}
              icon={siteIcon(site)}
              zIndexOffset={site.incidentId ? 900 : 500}
              eventHandlers={{ click: () => onSelectSite(site.id) }}
              title={site.name}
            />
          ))
        : null}
      {detail && model.edges
        .filter((edge) => visibleIds.has(edge.id.split('->')[1]))
        .map((edge) => (
          <EdgeLayer key={edge.id} edge={edge} />
        ))}
      {detail && visibleNodes.map((node) => (
        <Marker
          key={node.id}
          ref={bindMarker(node.id)}
          position={[node.geo.lat, node.geo.lon]}
          icon={markerIcon(node, node.id === selectedNodeId)}
          zIndexOffset={node.incident?.role === 'root' ? 800 : node.kind === 'cabinet' ? 400 : 0}
          eventHandlers={{ click: () => onSelectNode(node.id) }}
          title={`${node.id}`}
        >
          <Popup className="livemap-popup" maxWidth={320} minWidth={280} autoPanPadding={[24, 24]}>
            <NodePopup node={node} incidents={incidents} />
          </Popup>
        </Marker>
      ))}
    </MapContainer>
  );
}
