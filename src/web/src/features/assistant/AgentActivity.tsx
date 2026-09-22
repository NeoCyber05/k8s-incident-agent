import React from 'react';

interface AgentActivityProps {
  phase: string;
}

export const AgentActivity: React.FC<AgentActivityProps> = ({ phase }) => (
  <div className="assistant-activity" role="status" aria-live="polite">
    <span className="assistant-activity-dots" aria-hidden="true">
      <i />
      <i />
      <i />
    </span>
    <span>{phase}</span>
  </div>
);
