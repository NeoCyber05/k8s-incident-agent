import type { LucideIcon } from 'lucide-react';
import { Activity, BellRing, FlaskConical, MessageSquareText, PlugZap, Server } from 'lucide-react';

export interface NavigationItem { label: string; to: string; end?: boolean; icon: LucideIcon; }
export interface NavigationGroup { key: 'operations' | 'testing' | 'system'; label: string; items: NavigationItem[]; }

export const navigationGroups: NavigationGroup[] = [
  {
    key: 'operations',
    label: 'Vận hành',
    items: [
      { label: 'Dashboard', to: '/dashboard', icon: Activity },
      { label: 'Mục tiêu vận hành', to: '/targets', icon: Server },
      { label: 'Sự cố', to: '/', end: true, icon: BellRing },
      { label: 'Trợ lý AI', to: '/assistant', icon: MessageSquareText },
    ],
  },
  { key: 'testing', label: 'Kiểm thử', items: [{ label: 'Mô phỏng', to: '/lab', icon: FlaskConical }] },
  { key: 'system', label: 'Hệ thống', items: [{ label: 'Integrations', to: '/integrations', icon: PlugZap }] },
];
