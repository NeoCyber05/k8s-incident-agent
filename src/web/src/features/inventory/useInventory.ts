import { useMutation, useQueries, useQueryClient } from '@tanstack/react-query';
import { deleteItem, inventoryQueryKeys, listItems, saveItem } from './api';
import type {
  CabinetRecord, DeviceRecord, DeviceTypeRecord, InventoryKind, SiteRecord, SwitchRecord, UplinkRecord,
} from './types';

const KINDS: InventoryKind[] = ['device-types', 'sites', 'uplinks', 'cabinets', 'switches', 'devices'];

export interface InventoryData {
  deviceTypes: DeviceTypeRecord[];
  sites: SiteRecord[];
  uplinks: UplinkRecord[];
  cabinets: CabinetRecord[];
  switches: SwitchRecord[];
  devices: DeviceRecord[];
}

export function useInventory() {
  const results = useQueries({
    queries: KINDS.map((kind) => ({ queryKey: inventoryQueryKeys.kind(kind), queryFn: () => listItems(kind) })),
  });
  const error = results.find((result) => result.error)?.error ?? null;
  const isLoading = results.some((result) => result.isPending);
  const data: InventoryData | null =
    isLoading || error
      ? null
      : {
          deviceTypes: results[0].data as DeviceTypeRecord[],
          sites: results[1].data as SiteRecord[],
          uplinks: results[2].data as UplinkRecord[],
          cabinets: results[3].data as CabinetRecord[],
          switches: results[4].data as SwitchRecord[],
          devices: results[5].data as DeviceRecord[],
        };
  return { data, error, isLoading };
}

export type InventoryOp =
  | { action: 'save'; kind: InventoryKind; id: string; body: unknown; create: boolean }
  | { action: 'delete'; kind: InventoryKind; id: string };

export function useInventoryWrite() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (op: InventoryOp) =>
      op.action === 'save' ? saveItem(op.kind, op.id, op.body, op.create) : deleteItem(op.kind, op.id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: inventoryQueryKeys.all });
      void queryClient.invalidateQueries({ queryKey: ['its'] });
    },
  });
}

/** Operator-facing text for a failed write (message + blocking dependents). */
export function describeError(error: unknown): string {
  if (!error) return '';
  const dependents = (error as { dependents?: string[] }).dependents ?? [];
  const message = error instanceof Error ? error.message : String(error);
  return dependents.length ? `${message} (phụ thuộc: ${dependents.join(', ')})` : message;
}
