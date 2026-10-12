import type { IncidentListItem, IncidentSeverity } from '../incidents/types';
import type { ItsIncident } from '../livemap/types';

export type AttentionDomain = 'its' | 'service';
export type AttentionScope = 'total' | AttentionDomain;

export interface AttentionItem {
  id: string;
  title: string;
  severity: IncidentSeverity;
  domain: AttentionDomain;
  predictive: boolean;
  openedAt: string;
}

export interface AttentionCounts {
  real: number;
  predictive: number;
}

export interface AttentionSummary {
  /** Open incidents, real before predictive, newest first within each group. */
  items: AttentionItem[];
  total: AttentionCounts;
  byDomain: Record<AttentionDomain, AttentionCounts>;
}

export interface AttentionChange {
  kind: 'opened' | 'escalated';
  item: AttentionItem;
}

/** Incident id → predictive flag at the time it was last observed. */
export type AttentionSnapshot = Record<string, boolean>;

const emptyCounts = (): AttentionCounts => ({ real: 0, predictive: 0 });

function tally(counts: AttentionCounts, item: AttentionItem) {
  if (item.predictive) counts.predictive += 1;
  else counts.real += 1;
}

const openedTime = (item: AttentionItem) => Date.parse(item.openedAt) || 0;

/**
 * Merge the generic incident list with the ITS topology list.
 * `its === null` means the ITS list is unavailable: every incident is then a
 * non-predictive service incident.
 */
export function buildAttention(incidents: IncidentListItem[], its: ItsIncident[] | null): AttentionSummary {
  const itsById = new Map((its ?? []).map((incident) => [incident.incident_id, incident]));
  const items = incidents
    .filter((incident) => incident.status === 'OPEN')
    .map((incident): AttentionItem => {
      const itsIncident = itsById.get(incident.id);
      return {
        id: incident.id,
        title: incident.title,
        severity: incident.current_severity,
        domain: itsIncident ? 'its' : 'service',
        predictive: itsIncident?.predictive === true,
        openedAt: incident.opened_at,
      };
    })
    .sort((a, b) => Number(a.predictive) - Number(b.predictive) || openedTime(b) - openedTime(a));

  const total = emptyCounts();
  const byDomain: Record<AttentionDomain, AttentionCounts> = { its: emptyCounts(), service: emptyCounts() };
  for (const item of items) {
    tally(total, item);
    tally(byDomain[item.domain], item);
  }
  return { items, total, byDomain };
}

export function countsFor(summary: AttentionSummary | null, scope: AttentionScope): AttentionCounts {
  if (!summary) return emptyCounts();
  return scope === 'total' ? summary.total : summary.byDomain[scope];
}

export function snapshotOf(items: AttentionItem[]): AttentionSnapshot {
  return Object.fromEntries(items.map((item) => [item.id, item.predictive]));
}

/** Changes worth a toast. `previous === null` is the first observation: nothing to report. */
export function diffAttention(previous: AttentionSnapshot | null, items: AttentionItem[]): AttentionChange[] {
  if (previous === null) return [];
  const changes: AttentionChange[] = [];
  for (const item of items) {
    if (!Object.prototype.hasOwnProperty.call(previous, item.id)) changes.push({ kind: 'opened', item });
    else if (previous[item.id] && !item.predictive) changes.push({ kind: 'escalated', item });
  }
  return changes;
}

export function attentionLabel(counts: AttentionCounts): string {
  const parts: string[] = [];
  if (counts.real > 0) parts.push(`${counts.real} sự cố`);
  if (counts.predictive > 0) parts.push(`${counts.predictive} cảnh báo sớm`);
  return parts.length > 0 ? parts.join(', ') : 'Không có sự cố đang mở';
}
