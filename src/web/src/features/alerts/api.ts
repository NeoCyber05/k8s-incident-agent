import { useQuery } from '@tanstack/react-query';
import { fetchAlerts } from '../../api/client';
import type { AlertListResponse } from '../../api/types';

export type AlertListFilters = { service?: string; environment?: string; status?: string; severity?: string; limit?: number; cursor?: string; };
export const alertKeys = {
  all: ['alerts'] as const,
  overview: () => [...alertKeys.all, 'overview'] as const,
  list: (filters: AlertListFilters) => [...alertKeys.all, 'list', filters] as const,
};
export { fetchAlerts };

export function useAlertOverview() {
  return useQuery<AlertListResponse, Error, { openCount: number }>({
    queryKey: alertKeys.overview(),
    queryFn: () => fetchAlerts({ status: 'FIRING', limit: 1 }),
    select: (response) => ({ openCount: response.total }),
  });
}
