import type { LucideIcon } from 'lucide-react';
import { Activity, BellRing, Boxes, BrainCircuit, FlaskConical, MapPinned, MessageSquareText, Network, ScrollText, ShipWheel } from 'lucide-react';
import type { AttentionScope } from '../features/attention/attentionModel';

export interface NavigationItem { label: string; to: string; end?: boolean; icon: LucideIcon; attention?: AttentionScope; }
export interface NavigationGroup { key: 'operations' | 'testing' | 'system'; label: string; items: NavigationItem[]; }

export const navigationGroups: NavigationGroup[] = [
  {
    key: 'operations',
    label: 'Vận hành',
    items: [
      { label: 'Sự cố', to: '/', end: true, icon: BellRing, attention: 'total' },
      { label: 'Tổng quan', to: '/dashboard', icon: Activity },
      { label: 'Bản đồ ITS', to: '/map', icon: MapPinned, attention: 'total' },
      { label: 'Dịch vụ Cloud', to: '/cloud-topology', icon: Network, attention: 'service' },
      { label: 'Thiết bị ITS', to: '/inventory', icon: Boxes, attention: 'its' },
      { label: 'Mục tiêu vận hành', to: '/targets', icon: ShipWheel, attention: 'service' },
      { label: 'Trợ lý AI', to: '/assistant', icon: MessageSquareText },
    ],
  },
  { key: 'testing', label: 'Kiểm thử', items: [{ label: 'Mô phỏng', to: '/lab', icon: FlaskConical }] },
  {
    key: 'system',
    label: 'Hệ thống',
    items: [
      { label: 'Provider', to: '/settings/ai', icon: BrainCircuit },
      { label: 'Định dạng log', to: '/settings/log-formats', icon: ScrollText },
    ],
  },
];
