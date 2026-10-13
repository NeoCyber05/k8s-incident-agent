import { expect, it } from 'vitest';
import { budgetFill, formatBudget, formatBurn, formatPercent, objectiveTarget } from './model';

it('formats measured ratios and keeps real zero values', () => {
  expect(formatPercent(.999)).toBe('99.9%');
  expect(formatPercent(1)).toBe('100%');
  expect(formatPercent(0)).toBe('0%');
  expect(formatBudget(.456)).toBe('45.6%');
  expect(formatBudget(-1)).toBe('Đã cạn');
  expect(formatBudget(0)).toBe('Đã cạn');
  expect(formatBurn(3)).toBe('3×');
  expect(formatBurn(.4)).toBe('0.4×');
  expect(formatBurn(0)).toBe('0×');
  expect(budgetFill(-1)).toBe(0);
  expect(budgetFill(1.4)).toBe(1);
});

it.each([null, undefined, NaN, Infinity, -Infinity])('keeps unavailable values (%s) unknown', value => {
  expect(formatPercent(value)).toBe('—');
  expect(formatBudget(value)).toBe('—');
  expect(formatBurn(value)).toBe('—');
  expect(budgetFill(value)).toBeNull();
});

it('describes gateway mean success and the share of minutes meeting P95', () => {
  expect(objectiveTarget({ kind: 'availability', objective: .99 })).toBe('≥ 99% thành công trung bình');
  expect(objectiveTarget({ kind: 'latency', objective: .95, threshold_ms: 300 })).toBe('95% số phút P95 ≤ 300 ms');
  expect(objectiveTarget({ kind: 'latency', objective: .95 })).toBe('95% số phút P95 ≤ — ms');
});
