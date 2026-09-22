import type { ReactNode } from 'react';

export interface StatusSummaryItem {
  label: ReactNode;
  value: ReactNode;
  className?: string;
}

export interface StatusSummaryProps {
  items: StatusSummaryItem[];
  className?: string;
}

export function StatusSummary({ items, className = '' }: StatusSummaryProps) {
  return (
    <dl className={`status-summary ${className}`.trim()}>
      {items.map((item, index) => (
        <div className="status-summary-item" key={`${String(item.label)}-${index}`}>
          <dt>{item.label}</dt>
          <dd className={item.className}>{item.value}</dd>
        </div>
      ))}
    </dl>
  );
}
