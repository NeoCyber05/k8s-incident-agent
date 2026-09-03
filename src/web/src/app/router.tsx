import React from 'react';
import { BrowserRouter, Route, Routes } from 'react-router-dom';
import { AppLayout } from './AppLayout';
import { AlertDetailPage } from '../features/alerts/AlertDetailPage';
import { AlertListPage } from '../features/alerts/AlertListPage';
import { LabPage } from '../features/lab/LabPage';

export const AppRouter: React.FC = () => {
  return (
    <BrowserRouter>
      <Routes>
        <Route element={<AppLayout />}>
          <Route path="/" element={<AlertListPage />} />
          <Route path="/lab" element={<LabPage />} />
          <Route path="/alerts/:id" element={<AlertDetailPage />} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
};
