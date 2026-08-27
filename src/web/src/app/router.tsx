import React from 'react';
import { BrowserRouter, Route, Routes } from 'react-router-dom';
import { AlertDetailPage } from '../features/alerts/AlertDetailPage';
import { AlertListPage } from '../features/alerts/AlertListPage';

export const AppRouter: React.FC = () => {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<AlertListPage />} />
        <Route path="/alerts/:id" element={<AlertDetailPage />} />
      </Routes>
    </BrowserRouter>
  );
};
