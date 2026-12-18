import React, { useState } from 'react';
import { ChevronDown, ChevronLeft, ChevronRight, Search } from 'lucide-react';
import { matchPath, NavLink, useLocation } from 'react-router-dom';
import { navigationGroups, type NavigationGroup } from './navigation';
import { useAlertOverview } from '../features/alerts/api';
import { StatusBadge } from '../components/StatusBadge';
import { AppLogo } from '../components/AppLogo';
import { NavAttentionDot } from '../features/attention/NavAttentionDot';

interface AppSidebarProps { isCollapsed: boolean; showCollapseControl: boolean; onToggleCollapsed: () => void; onOpenCommandPalette: () => void; }

const groupsKey = 'aiops.sidebar.groups';
const readGroups = (): Record<string, boolean> => { try { return JSON.parse(window.localStorage.getItem(groupsKey) ?? '{}'); } catch { return {}; } };

function useGroupDisclosure() {
  const [openGroups, setOpenGroups] = useState(readGroups);
  const toggle = (key: string, open: boolean) => setOpenGroups((current) => {
    const next = { ...current, [key]: open };
    try { window.localStorage.setItem(groupsKey, JSON.stringify(next)); } catch { /* Storage is optional. */ }
    return next;
  });
  return { openGroups, toggle };
}

const containsActiveRoute = (group: NavigationGroup, pathname: string) => group.items.some((item) => matchPath({ path: item.to, end: item.end ?? false }, pathname));

export function AlertOverviewBadge() {
  const overview = useAlertOverview();
  if (overview.isPending) return <StatusBadge className="shell-alert-badge">Đang tải cảnh báo</StatusBadge>;
  if (overview.isError) return <StatusBadge className="shell-alert-badge" tone="warning">Không tải được cảnh báo</StatusBadge>;
  return <StatusBadge className="shell-alert-badge" tone={overview.data.openCount > 0 ? 'danger' : 'success'}>{overview.data.openCount} cảnh báo đang phát</StatusBadge>;
}

export const AppSidebar: React.FC<AppSidebarProps> = ({ isCollapsed, showCollapseControl, onToggleCollapsed, onOpenCommandPalette }) => {
  const { pathname } = useLocation();
  const { openGroups, toggle } = useGroupDisclosure();
  // The icon rail has room for every route, so groups only fold in the wide sidebar.
  const isRail = isCollapsed || !showCollapseControl;

  return (
    <aside className="app-sidebar" data-collapsed={isCollapsed} aria-label="Điều hướng ứng dụng">
      <div className="sidebar-brand"><AppLogo className="sidebar-brand-mark" /><span className="sidebar-brand-copy"><h1>AIOps</h1><small>Trung tâm vận hành</small></span></div>
      <button className="sidebar-search" type="button" onClick={onOpenCommandPalette} aria-label="Tìm trang (Ctrl K)" title="Tìm trang (Ctrl K)"><Search size={15} aria-hidden="true" /><span>Tìm trang…</span><kbd>Ctrl K</kbd></button>
      <nav className="sidebar-navigation" aria-label="Điều hướng chính">
        {navigationGroups.map((group) => {
          const hasActive = containsActiveRoute(group, pathname);
          const isOpen = !group.collapsible || isRail || hasActive || (openGroups[group.key] ?? group.defaultOpen ?? true);
          const headingId = `sidebar-group-${group.key}`;
          return (
            <section className="sidebar-nav-group" key={group.key} aria-labelledby={headingId} data-open={isOpen}>
              {group.collapsible
                ? <h2 id={headingId}><button className="sidebar-group-toggle" type="button" aria-expanded={isOpen} aria-controls={`${headingId}-items`} disabled={hasActive && !isRail} onClick={() => toggle(group.key, !isOpen)}><span>{group.label}</span>{isOpen ? null : <small>{group.items.length}</small>}<ChevronDown size={13} aria-hidden="true" /></button></h2>
                : <h2 id={headingId}>{group.label}</h2>}
              {isOpen ? <div className="sidebar-nav-items" id={`${headingId}-items`}>
                {group.items.map((item) => {
                  const Icon = item.icon;
                  return <NavLink className={({ isActive }) => `sidebar-nav-link${isActive ? ' is-active' : ''}`} end={item.end} key={item.to} to={item.to} aria-label={item.label} title={isRail ? item.label : undefined}><Icon size={17} aria-hidden="true" /><span>{item.label}</span>{item.attention ? <NavAttentionDot scope={item.attention} /> : null}</NavLink>;
                })}
              </div> : null}
            </section>
          );
        })}
      </nav>
      <div className="sidebar-footer">
        <AlertOverviewBadge />
        <span className="sidebar-telemetry"><i aria-hidden="true" />Telemetry trực tiếp</span>
        {showCollapseControl && <button className="sidebar-collapse-button" onClick={onToggleCollapsed} type="button" aria-label={isCollapsed ? 'Mở rộng thanh điều hướng' : 'Thu gọn thanh điều hướng'}>{isCollapsed ? <ChevronRight size={17} /> : <ChevronLeft size={17} />}<span>{isCollapsed ? 'Mở rộng' : 'Thu gọn'}</span></button>}
      </div>
    </aside>
  );
};
