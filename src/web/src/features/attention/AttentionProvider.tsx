import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { fetchIncidents } from '../incidents/api';
import {
  buildAttention,
  diffAttention,
  snapshotOf,
  type AttentionChange,
  type AttentionSnapshot,
  type AttentionSummary,
} from './attentionModel';

export const ATTENTION_REFRESH_MS = 30_000;
export const MAX_TOASTS = 3;
const SEEN_STORAGE_KEY = 'aiops.attention.seen';

// Prefix that api/sse.ts invalidates on `incident.updated`.
export const attentionKeys = {
  incidents: ['incidents', 'attention'] as const,
};

export interface AttentionToast extends AttentionChange {
  key: string;
}

export interface AttentionContextValue {
  summary: AttentionSummary | null;
  isError: boolean;
  toasts: AttentionToast[];
  dismissToast: (key: string) => void;
}

export const AttentionContext = createContext<AttentionContextValue | null>(null);

function readSeen(): AttentionSnapshot | null {
  try {
    const raw = sessionStorage.getItem(SEEN_STORAGE_KEY);
    return raw ? (JSON.parse(raw) as AttentionSnapshot) : null;
  } catch {
    return null;
  }
}

function writeSeen(snapshot: AttentionSnapshot) {
  try {
    sessionStorage.setItem(SEEN_STORAGE_KEY, JSON.stringify(snapshot));
  } catch {
    // Storage unavailable: toasts still work, they just may repeat after a reload.
  }
}

export function AttentionProvider({ children }: { children: React.ReactNode }) {
  const incidents = useQuery({
    queryKey: attentionKeys.incidents,
    queryFn: () => fetchIncidents({ status: 'OPEN', limit: 100 }),
    refetchInterval: ATTENTION_REFRESH_MS,
  });

  const summary = useMemo(() => {
    if (!incidents.data) return null;
    return buildAttention(incidents.data.items);
  }, [incidents.data]);

  const [toasts, setToasts] = useState<AttentionToast[]>([]);
  const seenRef = useRef<AttentionSnapshot | null | undefined>(undefined);
  const toastSeqRef = useRef(0);

  useEffect(() => {
    if (!summary) return;
    if (seenRef.current === undefined) seenRef.current = readSeen();
    const changes = diffAttention(seenRef.current, summary.items);
    const next = snapshotOf(summary.items);
    seenRef.current = next;
    writeSeen(next);
    if (changes.length === 0) return;
    setToasts((current) =>
      [
        ...current,
        ...changes.map((change) => ({
          ...change,
          key: `${change.kind}:${change.item.id}:${(toastSeqRef.current += 1)}`,
        })),
      ].slice(-MAX_TOASTS),
    );
  }, [summary]);

  const dismissToast = useCallback((key: string) => {
    setToasts((current) => current.filter((toast) => toast.key !== key));
  }, []);

  const value = useMemo<AttentionContextValue>(
    () => ({ summary, isError: incidents.isError && !incidents.data, toasts, dismissToast }),
    [summary, incidents.isError, incidents.data, toasts, dismissToast],
  );

  return <AttentionContext.Provider value={value}>{children}</AttentionContext.Provider>;
}

export function useAttention(): AttentionContextValue | null {
  return useContext(AttentionContext);
}
