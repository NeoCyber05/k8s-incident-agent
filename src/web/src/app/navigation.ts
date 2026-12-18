import type { LucideIcon } from 'lucide-react';
import {
  Activity,
  BellRing,
  BookOpen,
  Boxes,
  BrainCircuit,
  FlaskConical,
  Layers,
  MessageSquareText,
  Network,
  ScrollText,
} from 'lucide-react';
import type { AttentionScope } from '../features/attention/attentionModel';

export interface NavigationItem { label: string; to: string; end?: boolean; icon: LucideIcon; attention?: AttentionScope; }
// collapsible groups fold away in the sidebar; every route stays reachable from the Ctrl+K palette.
export interface NavigationGroup { key: 'operations' | 'kubernetes' | 'system'; label: string; items: NavigationItem[]; collapsible?: boolean; defaultOpen?: boolean; }

export const navigationGroups: NavigationGroup[] = [
  {
    key: 'operations',
    label: 'Vận hành',
    items: [
      { label: 'Sự cố', to: '/', end: true, icon: BellRing, attention: 'total' },
      { label: 'Tổng quan', to: '/dashboard', icon: Activity },
      { label: 'Trợ lý AI', to: '/assistant', icon: MessageSquareText },
    ],
  },
  {
    key: 'kubernetes',
    label: 'Kubernetes',
    collapsible: true,
    defaultOpen: true,
    items: [
      { label: 'Topology K8s', to: '/cloud-topology', icon: Network },
      { label: 'Workloads K8s', to: '/workloads', icon: Layers },
      { label: 'Targets K8s', to: '/targets', icon: Boxes },
    ],
  },
  {
    key: 'system',
    label: 'Hệ thống',
    collapsible: true,
    defaultOpen: false,
    items: [
      { label: 'Mô phỏng', to: '/lab', icon: FlaskConical },
      { label: 'Provider', to: '/settings/ai', icon: BrainCircuit },
      { label: 'Định dạng log', to: '/settings/log-formats', icon: ScrollText },
      { label: 'Runbooks', to: '/settings/runbooks', icon: BookOpen },
    ],
  },
];
