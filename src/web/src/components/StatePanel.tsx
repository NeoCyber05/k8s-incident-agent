import type { ReactNode } from 'react';

export type StatePanelState = 'loading' | 'empty' | 'error' | 'insufficient' | 'unavailable';

const defaultTitles: Record<StatePanelState, string> = {
  loading: 'Loading',
  empty: 'Nothing to show',
  error: 'Something went wrong',
  insufficient: 'Not enough data',
  unavailable: 'Data unavailable',
};

export interface StatePanelProps {
  state: StatePanelState;
  title?: ReactNode;
  description?: ReactNode;
  action?: ReactNode;
  className?: string;
}

export function StatePanel({ state, title, description, action, className = '' }: StatePanelProps) {
  const role = state === 'error' ? 'alert' : 'status';
  return (
    <section className={`state-panel state-panel-${state} ${className}`.trim()} role={role} data-state={state}>
      <div className="state-panel-content">
        <strong>{title ?? defaultTitles[state]}</strong>
        {description ? <p>{description}</p> : null}
        {action ? <div className="state-panel-action">{action}</div> : null}
      </div>
    </section>
  );
}
