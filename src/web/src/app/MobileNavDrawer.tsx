import React, { useLayoutEffect, useRef } from 'react';
import { Menu, X } from 'lucide-react';
import { NavLink } from 'react-router-dom';
import { navigationGroups } from './navigation';
import { AlertOverviewBadge } from './AppSidebar';
import { AppLogo } from '../components/AppLogo';
import { NavAttentionDot } from '../features/attention/NavAttentionDot';

interface MobileNavDrawerProps { isOpen: boolean; onClose: () => void; }

export const MobileNavDrawer: React.FC<MobileNavDrawerProps> = ({ isOpen, onClose }) => {
  const closeRef = useRef<HTMLButtonElement>(null);

  useLayoutEffect(() => {
    if (!isOpen) return undefined;
    const previouslyFocused = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const closeOnEscape = (event: KeyboardEvent) => { if (event.key === 'Escape') onClose(); };
    window.addEventListener('keydown', closeOnEscape);
    closeRef.current?.focus();
    return () => {
      window.removeEventListener('keydown', closeOnEscape);
      previouslyFocused?.focus();
    };
  }, [isOpen, onClose]);

  if (!isOpen) return null;
  return <div className="mobile-drawer-layer">
    <button className="mobile-drawer-backdrop" type="button" onClick={onClose} aria-label="Đóng lớp phủ điều hướng" />
    <aside className="mobile-nav-drawer" role="dialog" aria-modal="true" aria-label="Điều hướng">
      <div className="mobile-drawer-header"><AppLogo size={28} /><div><strong>AIOps</strong><span>Trung tâm vận hành</span></div><button ref={closeRef} className="mobile-drawer-close" type="button" onClick={onClose} aria-label="Đóng điều hướng"><X size={19} /></button></div>
      <nav className="mobile-drawer-navigation" aria-label="Điều hướng di động">
        {navigationGroups.map((group) => <section key={group.label}><h2>{group.label}</h2>{group.items.map((item) => { const Icon = item.icon; return <NavLink end={item.end} key={item.to} to={item.to} onClick={onClose}><Icon size={17} aria-hidden="true" /><span>{item.label}</span>{item.attention ? <NavAttentionDot scope={item.attention} /> : null}</NavLink>; })}</section>)}
      </nav>
      <AlertOverviewBadge />
    </aside>
  </div>;
};

export const MobileNavigationButton: React.FC<{ onOpen: () => void }> = ({ onOpen }) => (
  <button className="mobile-navigation-button" type="button" onClick={onOpen} aria-label="Mở điều hướng">
    <Menu size={19} />
  </button>
);
