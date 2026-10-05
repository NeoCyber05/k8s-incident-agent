// Full-colour street basemap (roads, water, parks, street names baked in) so
// operators can place a node against the real junction. Esri World Street Map
// needs no API key; deployments (or an offline tile server) override it with
// VITE_ITS_TILE_URL, and may add a separate label layer via VITE_ITS_TILE_LABELS_URL.
const env = import.meta.env as Record<string, string | undefined>;
const ESRI = 'https://server.arcgisonline.com/ArcGIS/rest/services';
export const BASEMAP = {
  url: env.VITE_ITS_TILE_URL || `${ESRI}/World_Street_Map/MapServer/tile/{z}/{y}/{x}`,
  labelsUrl: env.VITE_ITS_TILE_LABELS_URL || null,
  attribution:
    env.VITE_ITS_TILE_ATTRIBUTION ||
    'Tiles &copy; Esri &mdash; Esri, HERE, Garmin, &copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
  // Street tiles are reliable to z18 everywhere; Leaflet upscales beyond that.
  maxNativeZoom: Number(env.VITE_ITS_TILE_MAX_NATIVE_ZOOM || 18),
};
