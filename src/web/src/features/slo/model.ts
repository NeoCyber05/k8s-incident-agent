import type { KpiTone } from '../../components/KpiTile';
import type { SloObjective, SloState } from './types';

export const stateLabel: Record<SloState, string> = {
  met: 'Đạt mục tiêu', at_risk: 'Nguy cơ', breached: 'Vi phạm', no_data: 'Chưa có dữ liệu',
};
export const stateTone: Record<SloState, KpiTone | undefined> = {
  met: 'ok', at_risk: 'warn', breached: 'critical', no_data: undefined,
};
export const objectiveLabel: Record<SloObjective['kind'], string> = {
  availability: 'Khả dụng', latency: 'Độ trễ P95',
};

export function isMeasured(value: number | null | undefined): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

export function formatPercent(value: number | null | undefined, digits = 2): string {
  return isMeasured(value) ? `${Number((value * 100).toFixed(digits))}%` : '—';
}

export function formatBudget(value: number | null | undefined): string {
  return !isMeasured(value) ? '—' : value <= 0 ? 'Đã cạn' : formatPercent(value, 1);
}

export function formatBurn(value: number | null | undefined): string {
  return isMeasured(value) ? `${Number(value.toFixed(1))}×` : '—';
}

export function budgetFill(value: number | null | undefined): number | null {
  return isMeasured(value) ? Math.min(1, Math.max(0, value)) : null;
}

export function objectiveTarget(objective: Pick<SloObjective, 'kind' | 'objective' | 'threshold_ms'>): string {
  return objective.kind === 'availability'
    ? `≥ ${formatPercent(objective.objective)} thành công trung bình`
    : `${formatPercent(objective.objective)} số phút P95 ≤ ${isMeasured(objective.threshold_ms) ? objective.threshold_ms : '—'} ms`;
}
