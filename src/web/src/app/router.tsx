import React, { Suspense, lazy } from 'react';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { RealtimeQueryInvalidation } from '../api/sse';
import { AppLayout } from './AppLayout';
import { AlertDetailPage } from '../features/alerts/AlertDetailPage';
import { AlertListPage } from '../features/alerts/AlertListPage';
import { IncidentDetailPage } from '../features/incidents/IncidentDetailPage';
import { IncidentQueuePage } from '../features/incidents/IncidentQueuePage';
import { LabPage } from '../features/lab/LabPage';
import { DashboardPage } from '../features/dashboard/DashboardPage';
import { AiConnectionsPage } from '../features/llm/AiConnectionsPage';
import { AssistantPage } from '../features/assistant/AssistantPage';
import { InventoryPage } from '../features/inventory/InventoryPage';
import { TargetListPage } from '../features/targets/TargetListPage';
import { LogFormatListPage } from '../features/logformats/LogFormatListPage';
import { LogFormatWizardPage } from '../features/logformats/LogFormatWizard';
import { RunbookListPage } from '../features/runbooks/RunbookListPage';
import { RunbookUploadPage } from '../features/runbooks/RunbookUploadPage';
import { RunbookDetailPage } from '../features/runbooks/RunbookDetailPage';
import { StatePanel } from '../components/StatePanel';

// Leaflet is only needed on the map; keep it out of the main bundle.
const MapPage = lazy(() =>
  import('../features/maps/MapPage').then((module) => ({ default: module.MapPage })),
);
const CloudTopologyPage = lazy(() =>
  import('../features/cloudtopology/CloudTopologyPage').then((module) => ({ default: module.CloudTopologyPage })),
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
              <Suspense fallback={<StatePanel state="loading" title="Đang tải bản đồ hiện trường…" />}>
                <MapPage />
              </Suspense>
            }
          />
          <Route
            path="/cloud-topology"
            element={
              <Suspense fallback={<StatePanel state="loading" title="Đang tải topology dịch vụ cloud…" />}>
                <CloudTopologyPage />
              </Suspense>
            }
          />
          <Route path="/inventory" element={<InventoryPage />} />
          <Route path="/targets" element={<TargetListPage />} />
          <Route path="/lab" element={<LabPage />} />
          <Route path="/integrations" element={<Navigate to="/settings/ai" replace />} />
          <Route path="/settings/ai" element={<AiConnectionsPage />} />
          <Route path="/settings/log-formats" element={<LogFormatListPage />} />
          <Route path="/settings/log-formats/new" element={<LogFormatWizardPage />} />
          <Route path="/settings/log-formats/:logType/edit" element={<LogFormatWizardPage />} />
          <Route path="/settings/runbooks" element={<RunbookListPage />} />
          <Route path="/settings/runbooks/new" element={<RunbookUploadPage />} />
          <Route path="/settings/runbooks/:id" element={<RunbookDetailPage />} />
          <Route path="/assistant" element={<AssistantPage />} />
          <Route path="/assistant/:sessionId" element={<AssistantPage />} />
          <Route path="/alerts/:id" element={<AlertDetailPage />} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
};
