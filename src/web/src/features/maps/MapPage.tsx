import {lazy, Suspense} from 'react';
import {Navigate, useLocation, useSearchParams} from 'react-router-dom';
import './maps.css';
const Field = lazy(() => import('../livemap/LiveMapPage').then(m => ({default: m.LiveMapPage})));

export function MapPage() {
  const [params] = useSearchParams();
  const location = useLocation();
  if (params.get('view') === 'cloud') {
    const next = new URLSearchParams(params);
    next.delete('view');
    return <Navigate replace to={{pathname: '/cloud-topology', search: next.toString(), hash: location.hash}} />;
  }
  return <section className="maps-page" aria-label="Bản đồ hiện trường ITS">
    <Suspense fallback={<div className="map-loading" role="status">Đang tải bản đồ hiện trường…</div>}>
      <Field />
    </Suspense>
  </section>;
}
