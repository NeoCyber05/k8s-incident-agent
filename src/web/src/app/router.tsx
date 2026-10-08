import React, { Suspense, lazy } from 'react';
import { BrowserRouter, Route, Routes } from 'react-router-dom';
import { RealtimeQueryInvalidation } from '../api/sse';
import { AppLayout } from './AppLayout';
import { AlertDetailPage } from '../features/alerts/AlertDetailPage';
import { AlertListPage } from '../features/alerts/AlertListPage';
import { IncidentDetailPage } from '../features/incidents/IncidentDetailPage';
import { IncidentQueuePage } from '../features/incidents/IncidentQueuePage';
import { LabPage } from '../features/lab/LabPage';
import { DashboardPage } from '../features/dashboard/DashboardPage';
import { MarketplacePage } from '../features/integrations/MarketplacePage';
import { LlmSettingsPage } from '../features/llm/LlmSettingsPage';
import { AssistantPage } from '../features/assistant/AssistantPage';
import { InventoryPage } from '../features/inventory/InventoryPage';
import { TargetListPage } from '../features/targets/TargetListPage';
import { StatePanel } from '../components/StatePanel';

// Leaflet is only needed on the map; keep it out of the main bundle.
const LiveMapPage = lazy(() =>
  import('../features/livemap/LiveMapPage').then((module) => ({ default: module.LiveMapPage })),
);

export const AppRouter: React.FC = () => {
  return (
    <BrowserRouter>
      <RealtimeQueryInvalidation />
      <Routes>
        <Route element={<AppLayout />}>
          <Route path="/" element={<IncidentQueuePage />} />
          <Route path="/incidents/:id" element={<IncidentDetailPage />} />
          <Route path="/alerts" element={<AlertListPage />} />
          <Route path="/dashboard" element={<DashboardPage />} />
          <Route
            path="/map"
            element={
              <Suspense fallback={<StatePanel state="loading" title="Đang tải bản đồ…" />}>
                <LiveMapPage />
              </Suspense>
            }
          />
          <Route path="/inventory" element={<InventoryPage />} />
          <Route path="/targets" element={<TargetListPage />} />
          <Route path="/lab" element={<LabPage />} />
          <Route path="/integrations" element={<MarketplacePage />} />
          <Route path="/settings/ai" element={<LlmSettingsPage />} />
          <Route path="/assistant" element={<AssistantPage />} />
          <Route path="/assistant/:sessionId" element={<AssistantPage />} />
          <Route path="/alerts/:id" element={<AlertDetailPage />} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
};
