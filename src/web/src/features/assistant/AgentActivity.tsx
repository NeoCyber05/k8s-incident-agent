import React, { useEffect, useState } from 'react';

/** Seconds since the calling component mounted; ticks every 100 ms while `active`. */
export function useElapsedSeconds(active = true) {
  const [start] = useState(() => Date.now());
  const [now, setNow] = useState(start);
  useEffect(() => {
    if (!active) return undefined;
    const timer = window.setInterval(() => setNow(Date.now()), 100);
    return () => window.clearInterval(timer);
  }, [active]);
  return (now - start) / 1000;
}

interface AgentActivityProps {
  phase: string;
}

const RAYS = Array.from({ length: 8 }, (_, index) => index);

export const AgentActivity: React.FC<AgentActivityProps> = ({ phase }) => {
  const elapsed = useElapsedSeconds();
  return (
    <div className="assistant-activity" role="status" aria-live="polite">
      <span className="assistant-thinking-rays" aria-hidden="true">
        {RAYS.map((ray) => <i key={ray} style={{ '--ray': ray } as React.CSSProperties} />)}
      </span>
      {/* key remounts the label so each new phase rolls in */}
      <span className="assistant-thinking-label" key={phase}>{phase}</span>
      <span className="assistant-thinking-timer" aria-hidden="true">{elapsed.toFixed(1)}s</span>
    </div>
  );
};
