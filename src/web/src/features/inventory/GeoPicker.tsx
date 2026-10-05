import React from 'react';
import { CircleMarker, MapContainer, TileLayer, useMapEvents } from 'react-leaflet';
import 'leaflet/dist/leaflet.css';
import { BASEMAP } from '../livemap/basemap';

const HANOI = { lat: 21.0278, lon: 105.8342 };

const ClickCapture: React.FC<{ onPick: (lat: number, lon: number) => void }> = ({ onPick }) => {
  useMapEvents({ click: (event) => onPick(Number(event.latlng.lat.toFixed(6)), Number(event.latlng.lng.toFixed(6))) });
  return null;
};

export const GeoPicker: React.FC<{
  lat: number | null;
  lon: number | null;
  onPick: (lat: number, lon: number) => void;
}> = ({ lat, lon, onPick }) => {
  const center = lat !== null && lon !== null ? { lat, lon } : HANOI;
  return (
    <div className="inventory-geo">
      <MapContainer center={[center.lat, center.lon]} zoom={lat !== null ? 17 : 12} style={{ height: '100%' }}>
        <TileLayer url={BASEMAP.url} attribution={BASEMAP.attribution} maxNativeZoom={BASEMAP.maxNativeZoom} maxZoom={19} />
        <ClickCapture onPick={onPick} />
        {lat !== null && lon !== null ? <CircleMarker center={[lat, lon]} radius={7} /> : null}
      </MapContainer>
    </div>
  );
};
