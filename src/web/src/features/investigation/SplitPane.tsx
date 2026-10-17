import React, { useCallback, useRef, useState } from 'react';

const STORAGE_KEY = 'aiops.investigation.split';
const MIN_RATIO = 0.24;
const MAX_RATIO = 0.62;
const STEP = 0.02;

const clamp = (value: number) => Math.min(MAX_RATIO, Math.max(MIN_RATIO, value));

const readStoredRatio = (fallback: number) => {
  try {
    const stored = Number(window.localStorage.getItem(STORAGE_KEY));
    return Number.isFinite(stored) && stored > 0 ? clamp(stored) : fallback;
  } catch {
    return fallback;
  }
};

interface SplitPaneProps {
  left: React.ReactNode;
  right: React.ReactNode;
  defaultRatio?: number;
  /** Hides the right pane and handle; both stay mounted so their state survives. */
  leftOnly?: boolean;
}

export const SplitPane: React.FC<SplitPaneProps> = ({ left, right, defaultRatio = 0.36, leftOnly = false }) => {
  const [ratio, setRatio] = useState(() => readStoredRatio(defaultRatio));
  const containerRef = useRef<HTMLDivElement>(null);

  const commit = useCallback((value: number) => {
    const next = clamp(value);
    setRatio(next);
    try {
      window.localStorage.setItem(STORAGE_KEY, next.toFixed(3));
    } catch {
      // Storage can be unavailable (private mode); the split still works for this session.
    }
  }, []);

  const onPointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    const container = containerRef.current;
    if (!container) return;
    event.preventDefault();
    const bounds = container.getBoundingClientRect();
    const handle = event.currentTarget;
    handle.setPointerCapture?.(event.pointerId);
    const move = (moveEvent: PointerEvent) => commit((moveEvent.clientX - bounds.left) / bounds.width);
    const stop = () => {
      handle.removeEventListener('pointermove', move);
      handle.removeEventListener('pointerup', stop);
      handle.removeEventListener('pointercancel', stop);
      container.removeAttribute('data-dragging');
    };
    container.setAttribute('data-dragging', 'true');
    handle.addEventListener('pointermove', move);
    handle.addEventListener('pointerup', stop);
    handle.addEventListener('pointercancel', stop);
  };

  return (
    <div className="inv-split" data-left-only={leftOnly || undefined} ref={containerRef} style={{ '--inv-split': `${(ratio * 100).toFixed(2)}%` } as React.CSSProperties}>
      <div className="inv-split-pane inv-split-left">{left}</div>
      <div
        className="inv-split-handle"
        role="separator"
        aria-orientation="vertical"
        aria-label="Kéo để đổi độ rộng khung"
        aria-valuemin={Math.round(MIN_RATIO * 100)}
        aria-valuemax={Math.round(MAX_RATIO * 100)}
        aria-valuenow={Math.round(ratio * 100)}
        tabIndex={0}
        onPointerDown={onPointerDown}
        onDoubleClick={() => commit(defaultRatio)}
        onKeyDown={(event) => {
          if (event.key === 'ArrowLeft') commit(ratio - STEP);
          else if (event.key === 'ArrowRight') commit(ratio + STEP);
          else if (event.key === 'Home') commit(MIN_RATIO);
          else if (event.key === 'End') commit(MAX_RATIO);
          else return;
          event.preventDefault();
        }}
      >
        <span aria-hidden="true" />
      </div>
      <div className="inv-split-pane inv-split-right">{right}</div>
    </div>
  );
};
