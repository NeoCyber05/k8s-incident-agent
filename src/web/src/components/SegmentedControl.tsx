import type { ReactNode } from 'react';
import type { KpiTone } from './KpiTile';

// Ported from versus-incident (MIT); see ./versus-incident.LICENSE.
export interface SegmentOption<T extends string> {
  value: T;
  label: ReactNode;
  count?: number;
  tone?: KpiTone;
}

export function SegmentedControl<T extends string>({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: T;
  options: SegmentOption<T>[];
  onChange: (value: T) => void;
}) {
  return (
    <div className="ui-segmented" role="group" aria-label={label}>
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          aria-pressed={value === option.value}
          data-tone={option.tone}
          onClick={() => onChange(option.value)}
        >
          {option.label}
          {option.count != null && <small>{option.count}</small>}
        </button>
      ))}
    </div>
  );
}
