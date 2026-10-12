import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { ForecastEvidence } from './ForecastEvidence';
import type { LabPredictionEvidence } from '../../api/types';

describe('ForecastEvidence', () => {
  it('renders placeholder when prediction is null or undefined', () => {
    const { rerender } = render(<ForecastEvidence prediction={null} />);
    expect(screen.getByText('Chưa có dữ liệu dự báo sớm cho phiên này.')).toBeInTheDocument();

    rerender(<ForecastEvidence prediction={undefined} />);
    expect(screen.getByText('Chưa có dữ liệu dự báo sớm cho phiên này.')).toBeInTheDocument();
  });

  it('renders P01 robust_linear forecast evidence with confidence interval and hindcast validation', () => {
    const p01Evidence: LabPredictionEvidence = {
      algorithm: 'robust_linear',
      monitor_id: 'cabinet-thermal-forecast',
      config_version: 'v1',
      model_version: '2026.10',
      entity_id: 'CB-01',
      evaluated_at: '2026-10-11T12:00:00Z',
      data_status: 'READY',
      observed: 54.2,
      limit: 65.0,
      slope_per_second: 0.0333,
      central_eta_seconds: 324.0,
      bound_eta_seconds: 240.0,
      prediction_at_horizon: 68.5,
      prediction_lower: 66.0,
      prediction_upper: 71.0,
      hindcast_origin_count: 24,
      hindcast_error_q90: 1.25,
      evidence_ref: 'state-1:snap-42',
    };

    render(<ForecastEvidence prediction={p01Evidence} />);

    expect(screen.getByText('Bằng chứng dự báo (robust_linear)')).toBeInTheDocument();
    expect(screen.getByText('CB-01')).toBeInTheDocument();
    expect(screen.getByText('READY')).toBeInTheDocument();
    expect(screen.getByText('cabinet-thermal-forecast')).toBeInTheDocument();
    // Observed / Limit
    expect(screen.getByText(/54.20/)).toBeInTheDocument();
    expect(screen.getByText(/\/ 65.00/)).toBeInTheDocument();
    // ETA with bound
    expect(screen.getByText(/Trung tâm: 5m 24s/)).toBeInTheDocument();
    expect(screen.getByText(/Cận sớm: 4m 00s/)).toBeInTheDocument();
    // Confidence interval
    expect(screen.getByText(/\[66.00, 71.00\]/)).toBeInTheDocument();
    // Hindcast
    expect(screen.getByText(/24 điểm kiểm định/)).toBeInTheDocument();
    expect(screen.getByText(/Sai số Q90: 1.250/)).toBeInTheDocument();
    expect(screen.getByText(/Mã tham chiếu: state-1:snap-42/)).toBeInTheDocument();
  });

  it('renders P02 predict_linear without fabricated confidence interval or bound ETA', () => {
    const p02Evidence: LabPredictionEvidence = {
      algorithm: 'predict_linear',
      monitor_id: null,
      config_version: null,
      model_version: null,
      entity_id: 'CB-02',
      evaluated_at: '2026-10-11T12:00:00Z',
      data_status: 'READY',
      observed: 0.3,
      limit: 0.0,
      slope_per_second: -0.000833,
      central_eta_seconds: 360.0,
      bound_eta_seconds: null,
      prediction_at_horizon: -0.2,
      prediction_lower: null,
      prediction_upper: null,
      hindcast_origin_count: null,
      hindcast_error_q90: null,
      evidence_ref: null,
    };

    render(<ForecastEvidence prediction={p02Evidence} />);

    expect(screen.getByText('Bằng chứng dự báo (predict_linear)')).toBeInTheDocument();
    expect(screen.getByText('CB-02')).toBeInTheDocument();
    expect(screen.getByText(/Trung tâm: 6m 00s/)).toBeInTheDocument();
    // Never fabricated bound ETA or confidence interval
    expect(screen.queryByText(/Cận sớm:/)).not.toBeInTheDocument();
    expect(screen.getByText(/Không áp dụng dải tin cậy/)).toBeInTheDocument();
    expect(screen.queryByText(/điểm kiểm định/)).not.toBeInTheDocument();
  });

  it('renders warming up status and quality reason warnings', () => {
    const warmingEvidence: LabPredictionEvidence = {
      algorithm: 'robust_linear',
      entity_id: 'CB-01',
      evaluated_at: '2026-10-11T12:00:00Z',
      data_status: 'WARMING_UP',
      quality_reason: 'Chưa đủ 20 điểm hindcast để tính dải tin cậy',
      observed: 40.0,
      limit: 65.0,
    };

    render(<ForecastEvidence prediction={warmingEvidence} />);

    expect(screen.getByText('WARMING_UP')).toBeInTheDocument();
    expect(screen.getByText('Chưa đủ 20 điểm hindcast để tính dải tin cậy')).toBeInTheDocument();
    expect(screen.getByText(/Chưa đủ mẫu dải tin cậy/)).toBeInTheDocument();
  });
});
