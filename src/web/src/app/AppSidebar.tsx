import React from 'react';
import { ChevronLeft, ChevronRight, Radio } from 'lucide-react';
import { NavLink } from 'react-router-dom';
import { navigationGroups } from './navigation';
import { useAlertOverview } from '../features/alerts/api';
import { StatusBadge } from '../components/StatusBadge';
import { NavAttentionDot } from '../features/attention/NavAttentionDot';

interface AppSidebarProps { isCollapsed: boolean; showCollapseControl: boolean; onToggleCollapsed: () => void; }

export function AlertOverviewBadge() {
  const overview = useAlertOverview();
  if (overview.isPending) return <StatusBadge className="shell-alert-badge">Đang tải cảnh báo</StatusBadge>;
  if (overview.isError) return <StatusBadge className="shell-alert-badge" tone="warning">Không tải được cảnh báo</StatusBadge>;
  return <StatusBadge className="shell-alert-badge" tone={overview.data.openCount > 0 ? 'danger' : 'success'}>{overview.data.openCount} cảnh báo đang phát</StatusBadge>;
}

export const AppSidebar: React.FC<AppSidebarProps> = ({ isCollapsed, showCollapseControl, onToggleCollapsed }) => (
  <aside className="app-sidebar" data-collapsed={isCollapsed} aria-label="Điều hướng ứng dụng">
    <div className="sidebar-brand"><span className="sidebar-brand-mark" aria-hidden="true"><Radio size={17} /></span><span className="sidebar-brand-copy"><h1>AIOps</h1><small>Trung tâm vận hành</small></span></div>
    <nav className="sidebar-navigation" aria-label="Điều hướng chính">
      {navigationGroups.map((group) => (
        <section className="sidebar-nav-group" key={group.key} aria-labelledby={`sidebar-group-${group.key}`}>
          <h2 id={`sidebar-group-${group.key}`}>{group.label}</h2>
          {group.items.map((item) => {
            const Icon = item.icon;
            return <NavLink className={({ isActive }) => `sidebar-nav-link${isActive ? ' is-active' : ''}`} end={item.end} key={item.to} to={item.to} aria-label={item.label}><Icon size={17} aria-hidden="true" /><span>{item.label}</span>{item.attention ? <NavAttentionDot scope={item.attention} /> : null}</NavLink>;
          })}
        </section>
      ))}
    </nav>
    <div className="sidebar-footer">
      <AlertOverviewBadge />
      <span className="sidebar-telemetry"><i aria-hidden="true" />Telemetry trực tiếp</span>
      {showCollapseControl && <button className="sidebar-collapse-button" onClick={onToggleCollapsed} type="button" aria-label={isCollapsed ? 'Mở rộng thanh điều hướng' : 'Thu gọn thanh điều hướng'}>{isCollapsed ? <ChevronRight size={17} /> : <ChevronLeft size={17} />}<span>{isCollapsed ? 'Mở rộng' : 'Thu gọn'}</span></button>}
    </div>
  </aside>
);
